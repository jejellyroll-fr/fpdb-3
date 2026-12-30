"""Desktop setup for a first local import. No HUD is started by this wizard."""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWizard,
    QWizardPage,
)

from fpdb_3_legacy import Importer, interlocks
from fpdb_3_legacy.desktop_setup import RoomSetup, is_placeholder_hero, save_appearance, save_rooms, save_setup_state
from fpdb_3_legacy.disabled_sites import is_site_disabled
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("desktop_setup")


class _SetupWorker(QThread):
    progress = Signal(int)
    detail = Signal(str)

    def __init__(self, operation, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.result = None
        self.error = None
        self.importer = None
        self.cancelled = False

    def cancel(self):
        self.cancelled = True
        if self.importer is not None:
            self.importer.request_cancel()

    def run(self):
        try:
            self.result = self.operation(self)
        except Exception as exc:  # Worker errors are presented on the GUI thread.
            log.exception("Desktop setup operation failed")
            self.error = str(exc)
        finally:
            if self.importer is not None:
                try:
                    self.importer.close()
                except Exception as exc:
                    log.exception("Could not close the setup importer")
                    self.error = self.error or str(exc)


class _ImportPage(QWizardPage):
    def __init__(self, wizard):
        super().__init__(wizard)
        self.setup = wizard

    def isComplete(self):
        return self.setup.import_ok


def detect_rooms(config):
    """Return exact room matches only. Ambiguous network results remain manual."""
    from fpdb_3_legacy.DetectInstalledSites import DetectInstalledSites

    detector = DetectInstalledSites(config=config)
    results = list(detector.sitestatusdict.items())
    for collection in (
        detector.get_all_pokerstars_variants(),
        detector.get_all_ipoker_skins(),
        detector.get_all_partypoker_skins(),
    ):
        for result in collection:
            name = result.get("variant") or result.get("skin") or result.get("site")
            if name:
                results.append((name, result))

    def normalize(name):
        return "".join(c for c in name.casefold() if c.isalnum())

    supported = {normalize(site): site for site in config.supported_sites if not is_site_disabled(site)}
    found = {}
    for name, result in results:
        site = supported.get(normalize(name))
        if site and result.get("detected") and result.get("hhpath"):
            found.setdefault(
                site, RoomSetup(site, result.get("heroname", ""), result["hhpath"], result.get("tspath", ""))
            )
    return list(found.values())


def import_rooms(worker, config, settings, rooms, sql):
    """Use the normal bulk importer with HUD and file moves disabled."""
    local_settings = dict(settings, moveimportedfiles=False, movefailedfiles=False)
    worker.importer = Importer.Importer(worker, local_settings, config, sql)
    importer = worker.importer
    importer.setMode("bulk")
    importer.setCallHud(False)
    importer.setThreads(-1)
    importer.set_progress_callbacks(
        start_cb=worker.progress.emit,
        update_cb=lambda name, count: worker.detail.emit(str(name)),
        end_cb=lambda: None,
    )
    for room in rooms:
        if worker.cancelled:
            return None
        importer.addBulkImportImportFileOrDir(room.history, site=room.site)
        if room.summaries and room.summaries != room.history:
            importer.addBulkImportImportFileOrDir(room.summaries, site=room.site)
    if worker.cancelled:
        return None
    return importer.runImport()


class DesktopSetup(QWizard):
    """Optional appearance, local room configuration and an explicit bulk import."""

    def __init__(self, config, settings, sql=None, parent=None, *, detect_on_entry=True):
        super().__init__(parent)
        self.config, self.settings, self.sql = config, settings, sql
        self.main_window = parent
        self.worker = None
        self.lease = None
        self.close_pending = False
        self.rooms = []
        self.import_ok = False
        self.open_viewer = False
        self._seen_files = set()
        self.detect_on_entry = detect_on_entry
        self.setWindowTitle(_("Desktop setup"))
        self.resize(800, 560)
        self.setOption(QWizard.WizardOption.HaveCustomButton1)
        self.setButtonText(QWizard.WizardButton.CustomButton1, _("Skip setup"))
        for button, label in (
            (QWizard.WizardButton.BackButton, _("Back")),
            (QWizard.WizardButton.NextButton, _("Next")),
            (QWizard.WizardButton.FinishButton, _("Complete setup")),
            (QWizard.WizardButton.CancelButton, _("Cancel")),
        ):
            self.setButtonText(button, label)
        self.customButtonClicked.connect(self._skip)
        self.setButtonLayout(
            [
                QWizard.WizardButton.CustomButton1,
                QWizard.WizardButton.Stretch,
                QWizard.WizardButton.BackButton,
                QWizard.WizardButton.NextButton,
                QWizard.WizardButton.FinishButton,
                QWizard.WizardButton.CancelButton,
            ]
        )
        self._appearance_page()
        self._rooms_page()
        self._import_page()
        self.currentIdChanged.connect(self._page_changed)

    def _appearance_page(self):
        from fpdb_3_legacy.ThemeManager import ThemeManager

        page = QWizardPage()
        page.setTitle(_("Welcome to fpdb"))
        page.setSubTitle(_("Choose an appearance if you like, then configure your poker rooms."))
        layout = QFormLayout(page)
        self.theme = QComboBox()
        manager = ThemeManager()
        self.theme.addItems(manager.get_available_qt_themes())
        self.theme.setCurrentText(self.config.general.get("qt_material_theme", manager.get_qt_material_theme()))
        self.original_theme = self.theme.currentText()
        layout.addRow(_("Appearance"), self.theme)
        self.addPage(page)

    def _rooms_page(self):
        page = QWizardPage()
        page.setTitle(_("Poker rooms"))
        page.setSubTitle(_("Detect local folders or add rooms manually. Names and paths stay in your local profile."))
        layout = QVBoxLayout(page)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([_("Room"), _("Hero name"), _("Hand-history folder"), _("Summary folder")])
        self.table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((155, 130, 210, 180)):
            self.table.setColumnWidth(column, width)
        self.table.itemChanged.connect(self._update_tooltip)
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        for label, callback in (
            (_("Detect rooms"), self._detect),
            (_("Add room"), lambda: self._add_room()),
            (_("Remove selected"), self._remove_room),
            (_("Browse folder"), self._browse),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.room_status = QLabel()
        self.room_status.setWordWrap(True)
        layout.addWidget(self.room_status)
        self.addPage(page)
        for site, values in self.config.supported_sites.items():
            hero = values.screen_name
            history = values.HH_path
            if (
                values.enabled
                and not is_placeholder_hero(hero)
                and history
                and "YOUR_OS_USER" not in history
                and "YOUR_SCREEN_NAME" not in history
            ):
                self._add_room(RoomSetup(site, hero, history, values.TS_path or ""))

    def _import_page(self):
        page = self.import_page = _ImportPage(self)
        page.setTitle(_("First import"))
        page.setSubTitle(_("Import the configured folders when you are ready. The HUD stays off."))
        layout = QVBoxLayout(page)
        self.sources = QLabel()
        self.sources.setWordWrap(True)
        layout.addWidget(self.sources)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.import_status = QLabel(_("Ready to import."))
        self.import_status.setWordWrap(True)
        layout.addWidget(self.import_status)
        self.import_button = QPushButton(_("Import now"))
        self.import_button.clicked.connect(self._import)
        layout.addWidget(self.import_button)
        self.viewer_button = QPushButton(_("Open Hand Viewer"))
        self.viewer_button.setEnabled(False)
        self.viewer_button.clicked.connect(self._open_viewer)
        layout.addWidget(self.viewer_button)
        layout.addStretch()
        self.addPage(page)

    def _add_room(self, room=None):
        row = self.table.rowCount()
        self.table.insertRow(row)
        combo = QComboBox()
        combo.addItems(sorted(site for site in self.config.supported_sites if not is_site_disabled(site)))
        if room:
            combo.setCurrentText(room.site)
        self.table.setCellWidget(row, 0, combo)
        self.table.setRowHeight(row, max(44, combo.sizeHint().height() + 8))
        for column, value in enumerate((room.hero, room.history, room.summaries) if room else ("", "", ""), start=1):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            self.table.setItem(row, column, item)

    def _read_rooms(self):
        return [
            RoomSetup(
                self.table.cellWidget(row, 0).currentText(),
                *(self.table.item(row, col).text() if self.table.item(row, col) else "" for col in range(1, 4)),
            )
            for row in range(self.table.rowCount())
        ]

    @staticmethod
    def _update_tooltip(item):
        if item.toolTip() != item.text():
            item.setToolTip(item.text())

    def _remove_room(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def _browse(self):
        row, col = self.table.currentRow(), self.table.currentColumn()
        if row < 0 or col not in (2, 3):
            self.room_status.setText(_("Select a hand-history or summary cell first."))
            return
        folder = QFileDialog.getExistingDirectory(self, _("Choose folder"))
        if folder:
            self.table.setItem(row, col, QTableWidgetItem(folder))

    def _detect(self):
        if self.worker is not None:
            return
        self.room_status.setText(_("Detecting local rooms…"))
        self._start_worker(lambda _worker: detect_rooms(self.config), self._detected)

    def _detected(self, found):
        existing = {room.site for room in self._read_rooms()}
        for room in found:
            if room.site not in existing:
                self._add_room(room)
                existing.add(room.site)
        self.room_status.setText(
            _("Review the detected names and folders before continuing.")
            if found
            else _("No matching rooms found. Add a room manually.")
        )

    def _start_worker(self, operation, callback):
        if self.worker is not None:
            return
        worker = _SetupWorker(operation, self)
        self.worker = worker
        self._worker_callback = callback
        self.button(QWizard.WizardButton.NextButton).setEnabled(False)
        self.button(QWizard.WizardButton.BackButton).setEnabled(False)
        self.button(QWizard.WizardButton.FinishButton).setEnabled(False)
        self.button(QWizard.WizardButton.CustomButton1).setEnabled(False)
        worker.progress.connect(self._progress)
        worker.detail.connect(self._detail)
        worker.finished.connect(self._worker_finished)
        worker.start()

    def _worker_finished(self):
        worker, self.worker = self.worker, None
        if self.lease is not None:
            self.lease.release()
            self.lease = None
        self.import_button.setEnabled(True)
        for button in (
            QWizard.WizardButton.NextButton,
            QWizard.WizardButton.BackButton,
            QWizard.WizardButton.FinishButton,
            QWizard.WizardButton.CustomButton1,
        ):
            self.button(button).setEnabled(True)
        if self.close_pending:
            worker.deleteLater()
            super().reject()
            return
        if worker.error:
            QMessageBox.warning(self, _("Desktop setup"), worker.error)
        elif not worker.cancelled:
            self._worker_callback(worker.result)
        worker.deleteLater()

    def _progress(self, total):
        self.progress.setRange(0, abs(total) or 1)
        self.progress.setValue(0)
        self._seen_files.clear()

    def _detail(self, filename):
        self._seen_files.add(filename)
        self.progress.setValue(min(len(self._seen_files), self.progress.maximum()))
        self.import_status.setText(filename)

    def _import(self):
        if self.worker is not None:
            return
        lock = self.settings.get("global_lock")
        try:
            acquired = lock is not None and lock.acquire(wait=False, source="Desktop setup")
        except (OSError, interlocks.LockUndeterminedError):
            log.exception("Could not acquire the import lock")
            acquired = False
        if not acquired:
            self.import_status.setText(_("Another import is running. Stop it and try again."))
            return
        self.lease = interlocks.ImportLockLease(lock)
        self.import_ok = False
        self.import_page.completeChanged.emit()
        self.viewer_button.setEnabled(False)
        self.import_button.setEnabled(False)
        self.import_status.setText(_("Importing…"))
        self.progress.setRange(0, 0)
        self._start_worker(
            lambda worker: import_rooms(worker, self.config, self.settings, self.rooms, self.sql), self._imported
        )

    def _imported(self, result):
        self.import_button.setEnabled(True)
        if result is None:
            self.import_status.setText(_("Import cancelled."))
            return
        stored, duplicates, partial, skipped, errors, _elapsed = result
        self.import_ok = stored > 0 or duplicates > 0
        self.import_page.completeChanged.emit()
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.import_status.setText(
            _(
                "Stored: {stored} · Duplicates: {duplicates} · Partial: {partial} · Skipped: {skipped} · Errors: {errors}"
            ).format(stored=stored, duplicates=duplicates, partial=partial, skipped=skipped, errors=errors)
        )
        self.viewer_button.setEnabled(self.import_ok)
        if self.main_window and hasattr(self.main_window, "refresh_after_import"):
            self.main_window.refresh_after_import(data_changed=stored > 0)

    def _open_viewer(self):
        if self.worker is not None or not self.import_ok:
            return
        try:
            save_setup_state(self.config, "complete")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, _("Desktop setup"), str(exc))
            return
        self.open_viewer = True
        self.accept()

    def _page_changed(self, page_id):
        if page_id == 1 and self.detect_on_entry and not self.table.rowCount():
            self.detect_on_entry = False
            self._detect()
        if page_id == 2:
            self.sources.setText("\n".join(f"{r.site} · {r.history}" for r in self.rooms))

    def validateCurrentPage(self):
        try:
            if self.currentId() == 0 and self.main_window and self.theme.currentText() != self.original_theme:
                from fpdb_3_legacy.ThemeManager import ThemeManager

                manager = ThemeManager()
                theme = self.theme.currentText()
                popup = manager.QT_TO_POPUP_MAPPING.get(theme, "material_dark")
                save_appearance(self.config, theme, popup)
                if manager.set_qt_material_theme(theme, save=False, apply_to_ui=False):
                    manager._apply_theme_to_application(theme)
                    manager.apply_legacy_polish()
                    self.main_window.update_title_bar_theme()
                    self.main_window.repaint()
                self.original_theme = theme
            elif self.currentId() == 1:
                rooms = save_rooms(self.config, self._read_rooms())
                if rooms != self.rooms:
                    self.import_ok = False
                    self.viewer_button.setEnabled(False)
                    self.import_page.completeChanged.emit()
                self.rooms = rooms
            elif self.currentId() == 2:
                if not self.import_ok:
                    self.import_status.setText(_("Import a hand first, or skip setup to finish later."))
                    return False
                save_setup_state(self.config, "complete")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, _("Desktop setup"), str(exc))
            return False
        return super().validateCurrentPage()

    def _skip(self):
        try:
            save_setup_state(self.config, "skipped")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, _("Desktop setup"), str(exc))
            return
        self.reject()

    def reject(self):
        if self.worker is not None:
            self.close_pending = True
            self.worker.cancel()
            return
        super().reject()

    def accept(self):
        if self.worker is None:
            super().accept()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
            return
        super().closeEvent(event)
