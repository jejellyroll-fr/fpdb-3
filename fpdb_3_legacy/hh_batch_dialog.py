"""Tools dialog for the isolated hand-history batch service (#1630)."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from datetime import timedelta
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.hh_batch import provisional, review_alignment
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchOptions,
    BatchReport,
    FileResult,
    FileState,
    PackageResult,
    PreviewResult,
    Profile,
    SourceItem,
)
from fpdb_3_legacy.hh_batch.policies import ContributorPolicy
from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob
from fpdb_3_legacy.i18n import gettext as _

_PREVIEW_LIMIT = 256 * 1024


class HandHistoryBatchDialog(QDialog):
    """Review staged copies before explicitly publishing them to a new folder."""

    def __init__(self, parent: QWidget | None = None) -> None:  # noqa: PLR0915
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(_("Anonymize Hand Histories"))
        self.resize(800, 680)
        self._active: QtBatchJob | None = None
        self._kind = ""
        # Keep closed Qt objects parent-owned until the dialog is destroyed.
        self._retired: list[QtBatchJob] = []
        self._preview_job: QtBatchJob | None = None
        self._preview: PreviewResult | None = None
        self._file_index: dict[int, FileResult] = {}
        self._item_index: dict[int, SourceItem] = {}
        self._provisional_dir: Path | None = None
        self._provisional_files: set[int] = set()
        self._reuse: provisional.Reuse | None = None
        self._active_reuse: provisional.Reuse | None = None
        self._superseded: set[QtBatchJob] = set()
        self._refresh = QTimer(self)
        self._refresh.setSingleShot(True)
        self._refresh.setInterval(350)
        self._refresh.timeout.connect(self._start_preview)
        self._closing = False
        self._page_offsets = [0]
        self._page_units = [0]
        self._page_text_units = 0
        self._next_offset: int | None = None

        self.inputs = QListWidget()
        self.inputs.setAccessibleName(_("Selected files and folders"))
        self.add_files = QPushButton(_("Add files…"))
        self.add_folder = QPushButton(_("Add folder…"))
        self.remove = QPushButton(_("Remove selected"))
        self.try_sample = QPushButton(_("Try a sample…"))
        self.profile = QComboBox()
        self.profile.addItem(_("Contributor — masked identifiers"), Profile.CONTRIBUTOR)
        self.profile.addItem(_("Developer fixture — identifiers retained"), Profile.DEVELOPER_FIXTURE)
        self.room = QComboBox()
        for room in ("PokerStars", "Unibet", "Winamax"):
            self.room.addItem(room)
        self.room.setEnabled(False)
        self.custom_shift = QCheckBox(_("Choose a time shift"))
        self.shift_weeks = QSpinBox()
        self.shift_weeks.setRange(1, 5200)
        self.shift_weeks.setValue(5)
        self.shift_weeks.setSuffix(_(" weeks earlier"))
        self.shift_weeks.setEnabled(False)
        self.policy_details = QPushButton(_("Explain privacy fields…"))
        self.highlight = QCheckBox(_("Highlight masked fields"))
        self.highlight.setChecked(True)
        self.destination = QLineEdit()
        self.destination.setPlaceholderText(_("New output folder"))
        self.browse = QPushButton(_("Choose parent folder…"))
        self.review = QPushButton(_("Build preview"))
        self.cancel = QPushButton(_("Cancel processing"))
        self.cancel.setEnabled(False)
        self.progress = QProgressBar()
        self.status = QLabel(_("Choose files or folders to begin."))
        self.status.setWordWrap(True)
        self.files = QComboBox()
        self.files.setAccessibleName(_("Processed file"))
        self.hand = QSpinBox()
        self.hand.setAccessibleName(_("Preview hand number"))
        self.hand.setSpecialValueText(_("Entire file"))
        self.hand.setRange(0, 0)
        self.hand.setEnabled(False)
        self.hand_hint = QLabel()
        self.hand_hint.setWordWrap(True)
        self.masked = QPlainTextEdit()
        self.masked.setReadOnly(True)
        self.masked.setAccessibleName(_("Masked output"))
        self.original = QPlainTextEdit()
        self.original.setReadOnly(True)
        self.original.setAccessibleName(_("Original source"))
        self.original.hide()
        self.previous_page = QPushButton(_("Previous page"))
        self.next_page = QPushButton(_("Next page"))
        self.page_label = QLabel()
        pages = QHBoxLayout()
        pages.addWidget(self.previous_page)
        pages.addWidget(self.page_label)
        pages.addWidget(self.next_page)
        self.reveal = QCheckBox(_("Reveal original locally"))
        self.reveal.setEnabled(False)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setMaximumHeight(115)
        self.report.setAccessibleName(_("Privacy report"))
        self.names = QPushButton(_("Review output names…"))
        self.approve = QCheckBox(_("I reviewed this output and its retained information"))
        self.save = QPushButton(_("Save reviewed copies"))
        self.package = QPushButton(_("Create private package…"))
        self.offer_text = QPlainTextEdit()
        self.offer_text.setReadOnly(True)
        self.offer_text.setAccessibleName(_("Optional offer for manual review"))
        self.offer_text.setMaximumHeight(80)
        self.offer_text.hide()
        self.close_button = QPushButton(_("Close"))

        source_buttons = QHBoxLayout()
        for button in (self.add_files, self.add_folder, self.remove, self.try_sample):
            source_buttons.addWidget(button)
        form = QFormLayout()
        form.addRow(_("Profile"), self.profile)
        form.addRow(_("Fixture room"), self.room)
        shift_row = QHBoxLayout()
        shift_row.addWidget(self.custom_shift)
        shift_row.addWidget(self.shift_weeks)
        form.addRow(_("Time shift"), shift_row)
        form.addRow(self.policy_details)
        destination_row = QHBoxLayout()
        destination_row.addWidget(self.destination)
        destination_row.addWidget(self.browse)
        form.addRow(_("Output folder"), destination_row)
        actions = QHBoxLayout()
        actions.addWidget(self.review)
        actions.addWidget(self.cancel)
        panes = QSplitter(Qt.Orientation.Horizontal)
        panes.addWidget(self.masked)
        panes.addWidget(self.original)
        layout = QVBoxLayout(self)
        layout.addWidget(self.inputs)
        layout.addLayout(source_buttons)
        layout.addLayout(form)
        layout.addLayout(actions)
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        layout.addWidget(self.files)
        hand_row = QFormLayout()
        hand_row.addRow(_("Preview hand"), self.hand)
        layout.addLayout(hand_row)
        layout.addWidget(self.hand_hint)
        layout.addWidget(self.highlight)
        layout.addWidget(self.reveal)
        layout.addWidget(panes, 2)
        layout.addLayout(pages)
        layout.addWidget(self.report)
        layout.addWidget(self.names)
        layout.addWidget(self.approve)
        bottom = QHBoxLayout()
        bottom.addWidget(self.save)
        bottom.addWidget(self.package)
        bottom.addWidget(self.close_button)
        layout.addLayout(bottom)
        layout.addWidget(self.offer_text)

        self.add_files.clicked.connect(self._add_files)
        self.add_folder.clicked.connect(self._add_folder)
        self.remove.clicked.connect(self._remove)
        self.try_sample.clicked.connect(self._try_sample)
        self.profile.currentIndexChanged.connect(self._profile_changed)
        self.custom_shift.toggled.connect(self._shift_changed)
        self.shift_weeks.valueChanged.connect(self._shift_changed)
        self.policy_details.clicked.connect(self._explain_policy)
        self.highlight.toggled.connect(self._show_file)
        self.room.currentIndexChanged.connect(self._invalidate)
        self.destination.textChanged.connect(self._destination_changed)
        self.browse.clicked.connect(self._choose_destination)
        self.review.clicked.connect(self._start_preview)
        self.cancel.clicked.connect(self._cancel)
        self.files.currentIndexChanged.connect(self._configure_hand)
        self.files.currentIndexChanged.connect(self._file_changed)
        self.hand.valueChanged.connect(self._hand_changed)
        self.reveal.toggled.connect(self._show_file)
        self.masked.verticalScrollBar().valueChanged.connect(
            lambda value: self._sync_review_scroll(self.original, value)
        )
        self.original.verticalScrollBar().valueChanged.connect(
            lambda value: self._sync_review_scroll(self.masked, value)
        )
        self.previous_page.clicked.connect(self._previous_page)
        self.next_page.clicked.connect(self._next_page)
        self.names.clicked.connect(self._review_names)
        self.approve.toggled.connect(self._update_controls)
        self.save.clicked.connect(self._save)
        self.package.clicked.connect(self._package)
        self.close_button.clicked.connect(self.close)
        self._update_controls()

    def _try_sample(self) -> None:
        from fpdb_3_legacy.hh_sample_dialog import SampleDialog

        dialog = SampleDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _add_files(self) -> None:
        paths, _selected = QFileDialog.getOpenFileNames(self, _("Choose history files"))
        self._add(paths)

    def _add_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, _("Choose a history folder"))
        if path:
            self._add([path])

    def _add(self, paths: list[str]) -> None:
        existing = {self.inputs.item(i).text() for i in range(self.inputs.count())}
        for path in paths:
            if path and path not in existing:
                self.inputs.addItem(path)
                existing.add(path)
        self._invalidate()

    def _remove(self) -> None:
        row = self.inputs.currentRow()
        if row >= 0:
            self.inputs.takeItem(row)
            self._invalidate()

    def _profile_changed(self) -> None:
        self.room.setEnabled(self.profile.currentData() == Profile.DEVELOPER_FIXTURE)
        self._shift_changed()

    def _shift_changed(self, *_args) -> None:
        contributor = self.profile.currentData() == Profile.CONTRIBUTOR
        self.shift_weeks.setEnabled(contributor and self.custom_shift.isChecked())
        reuse = (provisional.capture(self._preview) or self._reuse or self._active_reuse) if contributor else None
        if self._active is not None:
            if self._kind != "preview" or reuse is None:
                return
            self._supersede_preview()
        self._invalidate()
        self._reuse = reuse
        if reuse is not None and self.inputs.count() and not self._closing:
            self._refresh.start()

    def _explain_policy(self) -> None:
        if self.profile.currentData() != Profile.CONTRIBUTOR:
            text = _("Developer fixtures retain original IDs and timestamps. Keep them private.")
        else:
            labels = {"required": _("Required"), "configurable": _("Configurable"),
                      "retained": _("Retained"), "unsupported": _("Unsupported")}
            text = "\n".join(
                f"{rule.category.value} · {labels[rule.treatment.value]} — {_(rule.explanation)}"
                for rule in ContributorPolicy("pokerstars_tournament_en").rules()
            )
        QMessageBox.information(self, _("Privacy fields"), text)

    def _choose_destination(self) -> None:
        parent = QFileDialog.getExistingDirectory(self, _("Choose an output parent folder"))
        if parent:
            self.destination.setText(str(Path(parent) / "anonymized-histories"))

    def _destination_changed(self) -> None:
        self.approve.setChecked(False)
        self._update_controls()

    def _invalidate(self) -> None:
        self._refresh.stop()
        self._reuse = None
        self.approve.setChecked(False)
        self.reveal.setChecked(False)
        self.original.hide()
        self.masked.clear()
        self.original.clear()
        self.report.clear()
        self.files.blockSignals(True)
        self.files.clear()
        self.files.blockSignals(False)
        self._preview = None
        self._file_index.clear()
        self._item_index.clear()
        self._provisional_dir = None
        self._provisional_files.clear()
        self.hand.blockSignals(True)
        self.hand.setRange(0, 0)
        self.hand.blockSignals(False)
        self.hand.setEnabled(False)
        self.hand_hint.clear()
        self.offer_text.clear()
        self.offer_text.hide()
        self._page_offsets = [0]
        self._page_units = [0]
        self._next_offset = None
        self.page_label.clear()
        if self._preview_job is not None:
            self._retire(self._preview_job)
            self._preview_job = None
        self.status.setText(_("A new preview is required after changing inputs or profile."))
        self._update_controls()

    def _update_controls(self, *_args) -> None:
        busy = self._active is not None
        for widget in (
            self.inputs,
            self.add_files,
            self.add_folder,
            self.remove,
            self.try_sample,
            self.profile,
            self.destination,
            self.browse,
        ):
            widget.setEnabled(not busy)
        self.room.setEnabled(not busy and self.profile.currentData() == Profile.DEVELOPER_FIXTURE)
        edit_shift = not busy or (self._kind == "preview" and self._active_reuse is not None)
        self.custom_shift.setEnabled(edit_shift and self.profile.currentData() == Profile.CONTRIBUTOR)
        self.shift_weeks.setEnabled(edit_shift and self.profile.currentData() == Profile.CONTRIBUTOR
                                    and self.custom_shift.isChecked())
        self.review.setEnabled(not busy and self.inputs.count() > 0)
        self.cancel.setEnabled(busy)
        browsing_provisional = busy and self._kind == "preview" and bool(self._provisional_files)
        self.files.setEnabled((not busy and self._preview is not None) or browsing_provisional)
        self.previous_page.setEnabled(not busy and len(self._page_offsets) > 1)
        self.next_page.setEnabled(not busy and self._next_offset is not None)
        self.hand.setEnabled(((not busy and self._preview is not None) or browsing_provisional)
                             and self.hand.maximum() > 0)
        ordinal = self.files.currentData()
        can_reveal = (self._preview is not None and self._preview.staging_dir is not None
                      and ordinal is not None
                      and (self._preview.staging_dir / "review" / f"{ordinal}.idx").is_file())
        self.reveal.setEnabled(not busy and can_reveal)
        self.names.setEnabled(not busy and self._preview is not None and self._preview.report.ready)
        self.approve.setEnabled(not busy and self._preview is not None and self._preview.report.ready)
        self.package.setEnabled(
            not busy
            and self._preview is not None
            and self._preview.report.ready
            and self._preview.options.profile is Profile.CONTRIBUTOR
            and self.approve.isChecked()
        )
        self.save.setEnabled(
            not busy
            and self._preview is not None
            and self._preview.report.ready
            and self.approve.isChecked()
            and bool(self.destination.text().strip())
        )

    def _start_preview(self) -> None:
        if self._active is not None or not self.inputs.count():
            return
        reuse = self._reuse
        self._invalidate()
        paths = [Path(self.inputs.item(i).text()) for i in range(self.inputs.count())]
        profile = Profile(self.profile.currentData())
        options = BatchOptions(
            profile=profile, room=self.room.currentText() if profile is Profile.DEVELOPER_FIXTURE else None,
            time_shift=-timedelta(weeks=self.shift_weeks.value())
            if profile is Profile.CONTRIBUTOR and self.custom_shift.isChecked() else None,
        )
        try:
            job = QtBatchJob.start_preview(paths, options, parent=self, reuse=reuse)
        except BatchError:
            self.status.setText(_("Could not start the preview."))
            return
        self._active_reuse = reuse
        self._watch(job, "preview")

    def _supersede_preview(self) -> None:
        """Cancel an obsolete revision without blocking the GUI or accepting its result."""
        job = self._active
        if job is None:
            return
        # Existing handlers reject jobs that are no longer active.
        self._superseded.add(job)
        job.finished.connect(lambda: self._discard_superseded(job))
        job.failed.connect(lambda _code: self._discard_superseded(job))
        self._active = None
        self._active_reuse = None
        job.cancel()

    def _discard_superseded(self, job: QtBatchJob) -> None:
        if job not in self._superseded:
            return
        self._superseded.remove(job)
        self._retire(job)
        if self._closing and not self._superseded and self._active is None:
            self.close()

    def _watch(self, job: QtBatchJob, kind: str) -> None:
        self._active = job
        self._kind = kind
        job.progressed.connect(lambda: self._progress(job))
        job.finished.connect(lambda: self._finished(job, kind))
        job.failed.connect(lambda code: self._failed(job, code))
        self.progress.setRange(0, 0)
        self.status.setText(_("Processing locally…"))
        self._update_controls()

    def _progress(self, job: QtBatchJob) -> None:
        if job is not self._active:
            return
        events = job.poll()
        if events:
            if self._kind == "preview":
                for event in events:
                    if event.stage == "preview" and event.file_ordinal is not None:
                        self._add_provisional(job, event.file_ordinal)
            event = events[-1]
            self.progress.setRange(0, max(1, event.total))
            self.progress.setValue(event.done)
            stages = {
                "scan": _("Scanning"),
                "identity": _("Resolving identities"),
                "transform": _("Masking"),
                "validate": _("Validating"),
                "save": _("Saving"),
            }
            self.status.setText(stages.get(event.stage, _("Processing locally…")))

    def _add_provisional(self, job: QtBatchJob, ordinal: int) -> None:
        if job is not self._active or ordinal in self._provisional_files:
            return
        directory = job.provisional_directory()
        if not provisional.count(directory, ordinal):
            return
        self._provisional_dir = directory
        self._provisional_files.add(ordinal)
        self.files.addItem(_("File %d · provisional") % ordinal, ordinal)
        self._update_controls()

    def _finished(self, job: QtBatchJob, kind: str) -> None:
        if job is not self._active:
            return
        try:
            result = job.result()
        except BatchError:
            self._failed(job)
            return
        self._active = None
        self._active_reuse = None
        self._provisional_dir = None
        self._provisional_files.clear()
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        if kind == "preview" and isinstance(result, PreviewResult) and not result.report.cancelled:
            self._preview_job, self._preview = job, result
            self._display_report(result)
        else:
            self._retire(job)
            if kind == "preview":
                self._invalidate()
            if isinstance(result, BatchReport) and result.cancelled:
                self.status.setText(_("Processing cancelled."))
            elif kind == "package" and isinstance(result, PackageResult):
                self.status.setText(_("Private package saved to %s") % result.path)
                self.offer_text.setPlainText(result.offer_text)
                self.offer_text.setVisible(bool(result.offer_text))
            elif kind == "save" and isinstance(result, BatchReport):
                self.status.setText(_("Saved locally to %s") % self.destination.text())
                self.approve.setChecked(False)
            else:
                self.status.setText(_("Processing cancelled or incomplete."))
        self._update_controls()
        if self._closing:
            self.close()

    def _retire(self, job: QtBatchJob) -> None:
        job.progressed.disconnect()
        job.finished.disconnect()
        job.failed.disconnect()
        job.close()
        self._retired.append(job)

    def _failed(self, job: QtBatchJob, code: str = "") -> None:
        if job is not self._active:
            return
        self._active = None
        self._active_reuse = None
        self._retire(job)
        if self._kind == "preview":
            self._invalidate()
        if self._kind in ("save", "package"):
            self._invalidate()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        messages = {
            "worker.cancelled": _("Processing cancelled."),
            "save.source_changed": _("A source changed. Build a new preview."),
            "save.destination_exists": _("The output folder already exists. Choose a new folder."),
            "save.permission_denied": _("Permission denied. Choose another output folder."),
        }
        self.status.setText(
            messages.get(code, _("The operation failed. Check the selection and destination, then retry."))
        )
        self._update_controls()
        if self._closing:
            self.close()

    def _display_report(self, preview: PreviewResult) -> None:
        report = preview.report
        rows = []
        states = {
            "validated": _("Validated"),
            "rejected": _("Rejected"),
            "skipped": _("Skipped"),
        }
        paths = {item.ordinal: item.path.name for item in preview.items}
        for file in report.files:
            codes = ", ".join(finding.code for finding in file.findings)
            state = states.get(file.state.value, file.state.value)
            rows.append(
                f"{file.ordinal}. {paths.get(file.ordinal, '—')} · {file.room or '—'} · {state} · {file.hands} — {codes}"
            )
        rows.extend(finding.code for finding in report.findings)
        if report.masked:
            rows.append(_("Masked fields") + " — " + ", ".join(f"{k}: {v}" for k, v in report.masked.items()))
        removed: dict[str, int] = {}
        for rows_removed in preview.removed_lines.values():
            for category, count in rows_removed:
                removed[category.value] = removed.get(category.value, 0) + count
        if removed:
            rows.append(_("Removed lines") + " — " + ", ".join(f"{key}: {value}" for key, value in removed.items()))
        if report.retained:
            retained = {
                "cards": _("Cards"),
                "actions": _("Actions"),
                "stakes": _("Stakes"),
                "prizes": _("Prizes"),
                "hand_ids": _("Hand IDs"),
                "tournament_ids": _("Tournament IDs"),
                "table_ids": _("Table IDs"),
                "source_timestamps": _("Original timestamps"),
            }
            rows.append(_("Retained information") + " — " + ", ".join(retained.get(k, k) for k in report.retained))
            rows.append(_("Distinctive play and retained details can still identify a hand."))
        self.report.setPlainText("\n".join(rows))
        self._file_index = {file.ordinal: file for file in report.files}
        self._item_index = {item.ordinal: item for item in preview.items}
        self.files.blockSignals(True)
        self.files.clear()
        for file in report.files:
            if file.state is FileState.VALIDATED:
                self.files.addItem(file.output_name, file.ordinal)
        self.files.blockSignals(False)
        self._configure_hand()
        self._file_changed()
        self.status.setText(_("Preview ready for review.") if report.ready else _("Preview has blocking checks."))

    def _file_changed(self, *_args) -> None:
        self._page_offsets = [0]
        self._page_units = [0]
        self._next_offset = None
        self.reveal.setChecked(False)
        self._show_file()

    def _previous_page(self) -> None:
        if len(self._page_offsets) > 1:
            self._page_offsets.pop()
            self._page_units.pop()
            self.reveal.setChecked(False)
            self._show_file()

    def _next_page(self) -> None:
        if self._next_offset is not None:
            self._page_offsets.append(self._next_offset)
            self._page_units.append(self._page_units[-1] + self._page_text_units)
            self.reveal.setChecked(False)
            self._show_file()

    def _show_file(self, *_args) -> None:
        self.masked.clear()
        self.original.clear()
        self.original.hide()
        if self.files.currentIndex() < 0:
            return
        ordinal = self.files.currentData()
        if self._preview is None:
            if self._provisional_dir is None or ordinal not in self._provisional_files:
                return
            entry = self._entry(ordinal, self.hand.value())
            try:
                content, self._next_offset = self._read_page(
                    self._provisional_dir / f"{ordinal}.txt", self._page_offsets[-1],
                    stop=entry.end if entry is not None else None,
                )
                self._page_text_units = len(content.encode("utf-16-le")) // 2
                self.masked.setPlainText(content)
                self.page_label.setText(_("Page %d · provisional") % len(self._page_offsets))
                self._update_controls()
            except OSError:
                self.status.setText(_("The provisional preview is unavailable. Wait for full validation."))
            return
        file = self._file_index.get(ordinal)
        entry = self._entry(ordinal, self.hand.value())
        if file is None or self._preview.staging_dir is None:
            return
        try:
            content, self._next_offset = self._read_page(
                self._preview.staging_dir / "out" / file.output_name, self._page_offsets[-1],
                stop=entry.end if entry is not None else None,
            )
            self._page_text_units = len(content.encode("utf-16-le")) // 2
            self.masked.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
            self.original.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
            self.masked.setPlainText(content)
            self._highlight_page(ordinal, content)
            self.page_label.setText(_("Page %d") % len(self._page_offsets))
            if self.reveal.isChecked():
                start = self._page_offsets[-1]
                try:
                    aligned, original, insertions = review_alignment.page(
                        self._preview.staging_dir / "review", ordinal, start,
                        start + len(content.encode("utf-8")), content,
                        hand_start=entry is not None and start == entry.start,
                    )
                except (OSError, ValueError):
                    self.reveal.blockSignals(True)
                    self.reveal.setChecked(False)
                    self.reveal.blockSignals(False)
                    self.status.setText(_("Aligned local review is unavailable for this page."))
                else:
                    self.masked.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
                    self.original.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
                    self.masked.setPlainText(aligned)
                    self._highlight_page(ordinal, content, insertions)
                    self.original.setPlainText(original)
                    self.original.show()
            self._update_controls()
        except OSError:
            self.status.setText(_("The local preview could not be read. Build a new preview."))
            self.approve.setChecked(False)
            self.approve.setEnabled(False)

    def _entry(self, ordinal: int, number: int):
        """Look up a private staged range without scanning the batch on the GUI thread."""
        if number < 1:
            return None
        if self._preview is None:
            if self._provisional_dir is not None and ordinal in self._provisional_files:
                return provisional.entry(self._provisional_dir, ordinal, number)
            return None
        entries = self._preview.hands
        index = bisect_left(entries, (ordinal, number), key=lambda hand: (hand.file_ordinal, hand.hand_ordinal))
        if index < len(entries):
            entry = entries[index]
            if ((entry.file_ordinal, entry.hand_ordinal) == (ordinal, number)
                    and entry.start is not None and entry.end is not None and 0 <= entry.start < entry.end):
                return entry
        return None

    def _configure_hand(self, *_args) -> None:
        ordinal = self.files.currentData()
        file = self._file_index.get(ordinal)
        count = file.hands if file is not None else (
            provisional.count(self._provisional_dir, ordinal)
            if self._provisional_dir is not None and ordinal in self._provisional_files else 0
        )
        indexed = count > 0 and self._entry(ordinal, count) is not None
        self.hand.blockSignals(True)
        self.hand.setRange(0, count if indexed else 0)
        self.hand.setValue(0)
        self.hand.blockSignals(False)
        self.hand.setEnabled(indexed and (self._active is None or self._kind == "preview"))
        self.hand_hint.setText(
            _("Provisional preview. Full batch validation is required before saving.")
            if self._preview is None and indexed else
            _("Select a hand from the validated snapshot. Changes to inputs or settings require a new preview.")
            if indexed else _("Individual hand preview is unavailable for this format. Review the full file.")
            if file is not None else ""
        )

    def _hand_changed(self, *_args) -> None:
        entry = self._entry(self.files.currentData(), self.hand.value())
        self._file_changed()
        self._page_offsets = [entry.start if entry is not None else 0]
        self._page_units = [entry.start_units if entry is not None and entry.start_units is not None else 0]
        self._next_offset = None
        self.reveal.setChecked(False)
        self._show_file()
    def _sync_review_scroll(self, target: QPlainTextEdit, value: int) -> None:
        if self.reveal.isChecked():
            scroll_bar = target.verticalScrollBar()
            scroll_bar.blockSignals(True)
            scroll_bar.setValue(value)
            scroll_bar.blockSignals(False)

    def _highlight_page(self, ordinal: int, content: str, insertions: list[int] | None = None) -> None:
        selections = []
        if self.highlight.isChecked() and self._preview is not None:
            start = self._page_units[-1]
            end = start + len(content.encode("utf-16-le")) // 2
            for span in self._preview.spans.get(ordinal, ()):
                left, right = max(start, span.start), min(end, span.end)
                if left >= right:
                    continue
                selection = QTextEdit.ExtraSelection()
                selection.cursor = self.masked.textCursor()
                relative_left, relative_right = left - start, right - start
                if insertions:
                    relative_left += bisect_right(insertions, relative_left)
                    relative_right += bisect_left(insertions, relative_right)
                selection.cursor.setPosition(relative_left)
                selection.cursor.setPosition(relative_right, QTextCursor.MoveMode.KeepAnchor)
                selection.format = QTextCharFormat()
                selection.format.setBackground(QColor("#ffe39a"))
                selection.format.setForeground(QColor("#292219"))
                selection.format.setToolTip(span.category.value)
                selections.append(selection)
        self.masked.setExtraSelections(selections)

    @staticmethod
    def _read_page(path: Path, offset: int, *, stop: int | None = None) -> tuple[str, int | None]:
        with path.open("rb") as stream:
            stream.seek(offset)
            limit = _PREVIEW_LIMIT if stop is None else min(_PREVIEW_LIMIT, max(0, stop - offset))
            data = stream.read(limit)
            more = (stop is None or offset + len(data) < stop) and bool(stream.read(1))
        if more:
            boundary = data.rfind(b"\n")
            if boundary >= 0:
                data = data[: boundary + 1]
            else:
                # Do not split a UTF-8 character at the page boundary.
                for trim in range(4):
                    try:
                        data.decode("utf-8")
                        break
                    except UnicodeDecodeError as error:
                        if error.reason != "unexpected end of data":
                            break
                        data = data[:-1]
        return data.decode("utf-8-sig", errors="replace"), offset + len(data) if more else None

    def _cancel(self) -> None:
        if self._active is not None:
            self._active.cancel()
            self.status.setText(_("Cancelling…"))

    def _review_names(self) -> None:
        """Review the proposed names and rebuild the batch if any file is omitted."""
        if self._active is not None or self._preview is None or not self._preview.report.ready:
            return
        files = [file for file in self._preview.report.files if file.state is FileState.VALIDATED]
        choice = QMessageBox(self)
        choice.setWindowTitle(_("Review output names"))
        choice.setText(_("Accept all proposed names or review each file."))
        all_button = choice.addButton(_("Accept all"), QMessageBox.ButtonRole.AcceptRole)
        each_button = choice.addButton(_("Review each"), QMessageBox.ButtonRole.ActionRole)
        choice.addButton(QMessageBox.StandardButton.Cancel)
        choice.exec()
        if choice.clickedButton() is all_button:
            self.approve.setChecked(False)
            self.status.setText(_("Output names accepted. Review the content before saving."))
            return
        if choice.clickedButton() is not each_button:
            return
        keep = self._review_each_name(files)
        if keep is None:
            return
        if len(keep) == len(files):
            self.approve.setChecked(False)
            self.status.setText(_("Output names accepted. Review the content before saving."))
            return
        if QMessageBox.question(
            self,
            _("Rebuild preview"),
            _("Skipping files changes the batch. Replace the input selection with the included files and build a new preview?"),
        ) != QMessageBox.StandardButton.Yes:
            return
        paths = [str(item.path) for item in self._preview.items if item.ordinal in keep]
        self.inputs.clear()
        for path in paths:
            self.inputs.addItem(path)
        self._invalidate()
        if paths:
            self._start_preview()
        else:
            self.status.setText(_("All files skipped. Choose inputs to build a new preview."))

    def _review_each_name(self, files: list) -> set[int] | None:
        keep = set()
        for file in files:
            answer = QMessageBox(self)
            answer.setWindowTitle(_("Review output name"))
            answer.setText(_("Include file %s as %s?") % (file.ordinal, file.output_name))
            accept = answer.addButton(_("Include"), QMessageBox.ButtonRole.AcceptRole)
            answer.addButton(_("Skip"), QMessageBox.ButtonRole.DestructiveRole)
            answer.addButton(QMessageBox.StandardButton.Cancel)
            answer.exec()
            if answer.clickedButton() is accept:
                keep.add(file.ordinal)
            elif answer.standardButton(answer.clickedButton()) == QMessageBox.StandardButton.Cancel:
                return None
        return keep

    def _save(self) -> None:
        if (
            self._active is not None
            or self._preview is None
            or not self.approve.isChecked()
            or not self.destination.text().strip()
        ):
            return
        try:
            job = QtBatchJob.start_save(self._preview, Path(self.destination.text().strip()), parent=self)
        except BatchError:
            self.status.setText(_("Could not start saving."))
            return
        self._watch(job, "save")

    def _package(self) -> None:
        if self._active is not None or self._preview is None or not self.approve.isChecked():
            return
        from fpdb_3_legacy.hh_package_dialog import PackageSelectionDialog

        selection = PackageSelectionDialog(self._preview, self)
        if selection.exec() != QDialog.DialogCode.Accepted:
            return
        path, _filter = QFileDialog.getSaveFileName(
            self,
            _("Choose a new private ZIP"),
            "private-hand-review.zip",
            _("ZIP archives (*.zip)"),
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not path:
            return
        destination = Path(path)
        if destination.suffix.lower() != ".zip":
            destination = destination.with_name(destination.name + ".zip")
        try:
            job = QtBatchJob.start_package(
                self._preview, selection.selections(), destination, descriptors=selection.descriptors(), parent=self
            )
        except BatchError:
            self.status.setText(_("Could not start the private package. Choose a new destination."))
            return
        self.offer_text.clear()
        self.offer_text.hide()
        self._watch(job, "package")

    def reject(self) -> None:
        self.close()

    def closeEvent(self, event) -> None:
        self._refresh.stop()
        if self._superseded:
            self._closing = True
            if self._active is not None:
                self._cancel()
            event.ignore()
            return
        if self._active is not None:
            self._closing = True
            self._cancel()
            event.ignore()
            return
        if self._preview_job is not None:
            self._retire(self._preview_job)
            self._preview_job = None
        self._preview = None
        self.original.clear()
        event.accept()


def open_hand_history_batch(parent: QWidget | None = None) -> HandHistoryBatchDialog:
    dialog = HandHistoryBatchDialog(parent)
    dialog.show()
    return dialog
