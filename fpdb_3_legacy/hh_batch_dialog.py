"""Tools dialog for the isolated hand-history batch service (#1630)."""

from __future__ import annotations

import os
from bisect import bisect_left, bisect_right
from datetime import timedelta
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTextEdit,
    QToolButton,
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


def _fit_menu_button(button: QToolButton) -> None:
    """Leave room for the menu arrow beside centered text in each Qt style."""
    indicator = button.style().pixelMetric(QStyle.PixelMetric.PM_MenuButtonIndicator, None, button)
    button.setMinimumWidth(button.fontMetrics().horizontalAdvance(button.text()) + 2 * indicator + 12)


class _MenuToolButton(QToolButton):
    """Keep the arrow clear when Qt changes the font or style at runtime."""

    def changeEvent(self, event):  # pylint: disable=invalid-name  # Qt override
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            _fit_menu_button(self)


class HandHistoryBatchDialog(QDialog):
    """Review staged copies before explicitly publishing them to a new folder."""

    def __init__(self, parent: QWidget | None = None) -> None:  # noqa: PLR0915
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(_("Anonymize Hand Histories"))
        screen = parent.screen() if parent is not None else QGuiApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        self.resize(min(1000, max(320, available.width() - 32)) if available else 1000,
                    min(650, max(240, available.height() - 48)) if available else 650)
        self._compact: bool | None = None
        self._drawer_open = False
        self._active: QtBatchJob | None = None
        self._kind = ""
        # Keep closed Qt objects parent-owned until the dialog is destroyed.
        self._retired: list[QtBatchJob] = []
        self._preview_job: QtBatchJob | None = None
        self._preview: PreviewResult | None = None
        self._folder_selections: dict[Path, tuple[Path, set[Path]]] = {}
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
        self._cancel_requested = False
        self._page_offsets = [0]
        self._page_units = [0]
        self._page_text_units = 0
        self._next_offset: int | None = None
        self._visible_content = ""
        self._visible_insertions: list[int] | None = None
        self._change_positions: list[int] = []
        self._change_index = -1

        self.inputs = QListWidget()
        self.inputs.setAccessibleName(_("Selected files and folders"))
        self.add_files = QPushButton(_("Add files…"))
        self.add_folder = QPushButton(_("Add folder…"))
        self.remove = QPushButton(_("Remove"))
        self.try_sample = QPushButton(_("Try a sample…"))
        self.profile = QComboBox()
        self.profile.setAccessibleName(_("Privacy profile"))
        self.profile.addItem(_("Contributor — masked identifiers"), Profile.CONTRIBUTOR)
        self.profile.addItem(_("Developer fixture — identifiers retained"), Profile.DEVELOPER_FIXTURE)
        self.room = QComboBox()
        self.room.setAccessibleName(_("Fixture room"))
        for room in ("PokerStars", "Unibet", "Winamax"):
            self.room.addItem(room)
        self.room.setEnabled(False)
        self.custom_shift = QCheckBox(_("Choose a time shift"))
        self.shift_weeks = QSpinBox()
        self.shift_weeks.setAccessibleName(_("Time shift in weeks"))
        self.shift_weeks.setRange(1, 5200)
        self.shift_weeks.setValue(5)
        self.shift_weeks.setSuffix(_(" weeks earlier"))
        self.shift_weeks.setEnabled(False)
        self.policy_details = QPushButton(_("Explain privacy fields…"))
        policy_text = self.policy_details.text()
        self.policy_details.setAccessibleName(policy_text)
        if self.policy_details.fontMetrics().horizontalAdvance(policy_text) > 250:
            words = policy_text.split()
            midpoint = len(words) // 2
            self.policy_details.setText(" ".join(words[:midpoint]) + "\n" + " ".join(words[midpoint:]))
        self.highlight = QCheckBox(_("Highlight masked fields"))
        self.highlight.setChecked(True)
        self.previous_change = QPushButton(_("Previous change on page"))
        self.next_change = QPushButton(_("Next change on page"))
        self.previous_change.setEnabled(False)
        self.next_change.setEnabled(False)
        self.destination = QLineEdit()
        self.destination.setAccessibleName(_("Output folder"))
        self.destination.setPlaceholderText(_("New output folder"))
        self.browse = QPushButton(_("Choose parent folder…"))
        self.review = QPushButton(_("Build preview"))
        self.cancel = QPushButton(_("Cancel processing"))
        self.cancel.setEnabled(False)
        self.progress = QProgressBar()
        self.progress.setAccessibleName(_("Processing progress"))
        self.status = QLabel(_("Choose files or folders to begin."))
        self.status.setWordWrap(True)
        self.files = QComboBox()
        self.files.setAccessibleName(_("Processed file"))
        self.hand = QSpinBox()
        self.hand.setAccessibleName(_("Preview hand number"))
        self.hand.setSpecialValueText(_("Entire file"))
        self.hand.setMinimumWidth(self.hand.fontMetrics().horizontalAdvance(self.hand.specialValueText()) + 40)
        self.hand.setRange(0, 0)
        self.hand.setEnabled(False)
        self.hand_hint = QLabel()
        self.hand_hint.setWordWrap(True)
        self.masked = QPlainTextEdit()
        self.masked.setReadOnly(True)
        self.masked.setMinimumHeight(110)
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
        self.settings_toggle = QToolButton()
        self.settings_toggle.setText(_("Files and settings"))
        self.settings_toggle.setCheckable(True)
        self.review_export = QPushButton(_("Review and export"))
        self.back_to_preview = QPushButton(_("Back to preview"))
        self.retained_summary = QLabel()
        self.retained_summary.setWordWrap(True)
        self.retained_scroll = QScrollArea()
        self.retained_scroll.setWidgetResizable(True)
        self.retained_scroll.setMinimumWidth(96)
        self.retained_scroll.setMaximumWidth(180)
        self.retained_scroll.setWidget(self.retained_summary)
        self.retained_scroll.hide()
        self.settings_panel = QWidget()
        self.pages = QStackedWidget()
        panes = QSplitter(Qt.Orientation.Horizontal)
        panes.addWidget(self.masked)
        panes.addWidget(self.original)
        panes.addWidget(self.retained_scroll)
        panes.setStretchFactor(0, 4)
        panes.setStretchFactor(1, 4)
        panes.setStretchFactor(2, 1)
        self._build_layout(panes, pages)
        # Keep review and privacy controls reachable with Tab on macOS, where
        # the native style can otherwise limit traversal to text fields.
        for control in self.findChildren(QAbstractButton):
            control.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.add_files.clicked.connect(self._add_files)
        self.add_folder.clicked.connect(self._add_folder)
        self.remove.clicked.connect(self._remove)
        self.try_sample.clicked.connect(self._try_sample)
        self.profile.currentIndexChanged.connect(self._profile_changed)
        self.custom_shift.toggled.connect(self._shift_changed)
        self.shift_weeks.valueChanged.connect(self._shift_changed)
        self.policy_details.clicked.connect(self._explain_policy)
        self.highlight.toggled.connect(self._refresh_highlight)
        self.previous_change.clicked.connect(lambda: self._navigate_change(-1))
        self.next_change.clicked.connect(lambda: self._navigate_change(1))
        self.room.currentIndexChanged.connect(self._settings_changed)
        self.destination.textChanged.connect(self._destination_changed)
        self.browse.clicked.connect(self._choose_destination)
        self.review.clicked.connect(self._start_preview)
        self.cancel.clicked.connect(self._cancel)
        self.files.currentIndexChanged.connect(self._configure_hand)
        self.files.currentIndexChanged.connect(self._file_changed)
        self.hand.valueChanged.connect(self._hand_changed)
        self.reveal.toggled.connect(self._redraw_preview)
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
        self.settings_toggle.toggled.connect(self._toggle_settings)
        self.inputs.currentRowChanged.connect(self._update_controls)
        self.review_export.clicked.connect(self._open_export)
        self.back_to_preview.clicked.connect(self._back_to_preview)
        self._update_controls()
        self._set_compact(self.width())

    def _build_layout(self, panes, pages):
        menu = self._build_settings()
        self._build_preview(panes, pages, menu)
        self._build_export()

    def _build_settings(self):
        add = _MenuToolButton()
        add.setText(_("Add"))
        add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        _fit_menu_button(add)
        menu = QMenu(add)
        menu.addAction(self.add_files.text(), self.add_files.click)
        menu.addAction(self.add_folder.text(), self.add_folder.click)
        add.setMenu(menu)
        self.inputs.setMinimumHeight(60)
        self.inputs.setMaximumHeight(160)
        self.room_warning = QLabel(_("Developer fixtures retain IDs and timestamps. Keep them private."))
        self.room_warning.setWordWrap(True)
        self.room_row = QWidget()
        room_layout = QVBoxLayout(self.room_row)
        room_layout.setContentsMargins(0, 0, 0, 0)
        room_label = QLabel(_("Fixture room"))
        room_label.setBuddy(self.room)
        room_layout.addWidget(room_label)
        room_layout.addWidget(self.room)
        room_layout.addWidget(self.room_warning)
        settings = QVBoxLayout(self.settings_panel)
        settings.addWidget(QLabel(_("History files")))
        settings.addWidget(self.inputs)
        source_row = QHBoxLayout()
        source_row.addWidget(add)
        source_row.addWidget(self.remove)
        source_row.addStretch(1)
        settings.addLayout(source_row)
        settings.addWidget(self.try_sample)
        profile_label = QLabel(_("Privacy profile"))
        profile_label.setBuddy(self.profile)
        settings.addWidget(profile_label)
        settings.addWidget(self.profile)
        settings.addWidget(self.room_row)
        settings.addWidget(self.custom_shift)
        settings.addWidget(self.shift_weeks)
        settings.addWidget(self.policy_details)
        settings.addStretch(1)
        self.settings_panel.setMinimumWidth(0)
        self.settings_scroll = QScrollArea()
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setWidget(self.settings_panel)
        self.settings_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.settings_scroll.setMaximumWidth(380)
        self.settings_scroll.setMinimumWidth(0)
        return menu

    def _build_preview(self, panes, pages, menu):
        self.report_toggle = QToolButton()
        self.report_toggle.setText(_("Privacy report"))
        self.report_toggle.setCheckable(True)
        self.report_toggle.setChecked(False)
        self.report_toggle.toggled.connect(self.report.setVisible)
        preview = QWidget()
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        nav = QHBoxLayout()
        nav.addWidget(self.files, 1)
        nav.addWidget(self.hand)
        preview_layout.addLayout(nav)
        preview_layout.addWidget(self.hand_hint)
        options = QHBoxLayout()
        options.addWidget(self.highlight)
        options.addWidget(self.reveal)
        preview_layout.addLayout(options)
        preview_layout.addWidget(panes, 1)
        preview_layout.addLayout(pages)
        changes = QHBoxLayout()
        changes.addWidget(self.previous_change)
        changes.addWidget(self.next_change)
        changes.addStretch(1)
        preview_layout.addLayout(changes)
        preview_layout.addWidget(self.report_toggle)
        preview_layout.addWidget(self.report)
        workspace = QWidget()
        workspace_layout = QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.addWidget(self.settings_toggle)
        self.workspace_split = QSplitter(Qt.Orientation.Horizontal)
        self.workspace_split.setChildrenCollapsible(False)
        self.workspace_split.addWidget(self.settings_scroll)
        self.preview_area = QStackedWidget()
        self.preview_area.addWidget(self._empty_preview(menu))
        self.preview_area.addWidget(preview)
        self.workspace_split.addWidget(self.preview_area)
        self.workspace_split.setStretchFactor(1, 1)
        self.workspace_split.setSizes([320, 700])
        workspace_layout.addWidget(self.workspace_split, 1)
        self.pages.addWidget(workspace)

    def _empty_preview(self, menu):
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch(1)
        heading = QLabel(_("Choose hand histories"))
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(heading)
        empty_add = _MenuToolButton()
        empty_add.setText(_("Add files or folders"))
        empty_add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        _fit_menu_button(empty_add)
        empty_add.setMenu(menu)
        empty_layout.addWidget(empty_add, 0, Qt.AlignmentFlag.AlignCenter)
        empty_sample = QPushButton(_("Try a sample…"))
        empty_sample.clicked.connect(self.try_sample.click)
        empty_layout.addWidget(empty_sample, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addStretch(1)
        return empty

    def _build_export(self):
        export = QWidget()
        export_layout = QVBoxLayout(export)
        export_layout.addWidget(QLabel(_("Review and export")))
        warning = QLabel(_("Check the output names, destination and retained information before approving. "
                           "Distinctive play can still identify a hand."))
        warning.setWordWrap(True)
        export_layout.addWidget(warning)
        self.export_summary = QPlainTextEdit()
        self.export_summary.setReadOnly(True)
        self.export_summary.setMaximumHeight(110)
        self.export_summary.setAccessibleName(_("Proposed output names"))
        export_layout.addWidget(self.export_summary)
        export_layout.addWidget(self.names)
        destination_label = QLabel(_("Output folder"))
        destination_label.setBuddy(self.destination)
        export_layout.addWidget(destination_label)
        destination_row = QHBoxLayout()
        destination_row.addWidget(self.destination, 1)
        destination_row.addWidget(self.browse)
        export_layout.addLayout(destination_row)
        self.destination_hint = QLabel(_("Choose a new destination. Existing files and folders are never overwritten."))
        self.destination_hint.setWordWrap(True)
        self.destination_hint.hide()
        export_layout.addWidget(self.destination_hint)
        export_layout.addWidget(self.approve)
        export_layout.addWidget(self.package)
        export_layout.addWidget(self.offer_text)
        export_layout.addStretch(1)
        self.pages.addWidget(export)

        layout = QVBoxLayout(self)
        layout.addWidget(self.pages, 1)
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        footer = QHBoxLayout()
        footer.addWidget(self.back_to_preview)
        footer.addStretch(1)
        for button in (self.cancel, self.review, self.review_export, self.save, self.close_button):
            button.setAutoDefault(False)
            footer.addWidget(button)
        layout.addLayout(footer)

    # pylint: disable-next=invalid-name
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "workspace_split"):
            self._set_compact(event.size().width())

    # pylint: disable-next=invalid-name
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        handle = self.windowHandle()
        if handle and not getattr(self, "_screen_connected", False):
            handle.screenChanged.connect(lambda _screen: QTimer.singleShot(0, self._fit_screen))
            self._screen_connected = True
        QTimer.singleShot(0, self._fit_screen)

    def _fit_screen(self) -> None:
        if not self.isVisible() or not self.screen():
            return
        available = self.screen().availableGeometry()
        frame = self.frameGeometry()
        extra_w = max(0, frame.width() - self.width())
        extra_h = max(0, frame.height() - self.height())
        self.resize(min(self.width(), max(1, available.width() - extra_w)),
                    min(self.height(), max(1, available.height() - extra_h)))
        frame = self.frameGeometry()
        self.move(max(available.left(), min(frame.left(), available.right() - frame.width() + 1)),
                  max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1)))

    def _set_compact(self, width: int) -> None:
        compact = width < 800
        if compact == self._compact:
            return
        self._compact = compact
        self._drawer_open = not compact
        self.settings_toggle.blockSignals(True)
        self.settings_toggle.setChecked(self._drawer_open)
        self.settings_toggle.blockSignals(False)
        self.settings_toggle.setVisible(compact)
        self.settings_scroll.setVisible(self._drawer_open)
        self.report.setVisible(self._preview is not None and self.report_toggle.isChecked())
        self.hand_hint.setVisible(not compact or not getattr(self, "_hand_hint_optional", False))
        if self._drawer_open:
            self.workspace_split.setSizes([320, max(320, width - 320)])

    def _toggle_settings(self, opened: bool) -> None:
        position = self.masked.verticalScrollBar().value()
        self._drawer_open = opened
        self.settings_scroll.setVisible(opened)
        if opened:
            self.workspace_split.setSizes([320, max(300, self.width() - 320)])
        QTimer.singleShot(0, lambda: self.masked.verticalScrollBar().setValue(position))

    def _open_export(self) -> None:
        if self._active is not None or self._preview is None or not self._preview.report.ready:
            return
        self.reveal.setChecked(False)
        self.approve.setChecked(False)
        files = (f"{file.output_name} · {file.hands}" for file in self._preview.report.files
                 if file.state is FileState.VALIDATED)
        self.export_summary.setPlainText("\n".join([*files, self.report.toPlainText()]))
        self.pages.setCurrentIndex(1)
        self._update_controls()

    def _back_to_preview(self) -> None:
        if self._active is not None:
            return
        self.approve.setChecked(False)
        self.pages.setCurrentIndex(0)
        self._update_controls()

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.WindowDeactivate and hasattr(self, "reveal"):
            self.reveal.setChecked(False)
            self.original.clear()
            self.original.hide()
        return super().event(event)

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
        existing = {self._input_path(self.inputs.item(i)) for i in range(self.inputs.count())}
        changed = False
        for path in paths:
            if path and path not in existing:
                self._add_input(path)
                existing.add(path)
                changed = True
        if not changed:
            return
        if self.inputs.count() and self.inputs.currentRow() < 0:
            self.inputs.setCurrentRow(0)
        self._settings_changed()

    @staticmethod
    def _input_path(item: QListWidgetItem) -> str:
        return item.data(Qt.ItemDataRole.UserRole) or item.text()

    def _add_input(self, path: str) -> None:
        item = QListWidgetItem(Path(path).name or path)
        item.setData(Qt.ItemDataRole.UserRole, path)
        item.setToolTip(path)
        self.inputs.addItem(item)

    def _input_statuses(self, preview: PreviewResult | None = None) -> None:
        results = {file.ordinal: file for file in preview.report.files} if preview else {}
        selected: dict[Path, list[FileResult]] = {
            Path(self._input_path(self.inputs.item(i))).absolute(): [] for i in range(self.inputs.count())
        }
        if preview:
            for source in preview.items:
                path = source.path.absolute()
                for parent in (path, *path.parents):
                    if parent in selected and source.ordinal in results:
                        selected[parent].append(results[source.ordinal])
        for index in range(self.inputs.count()):
            item = self.inputs.item(index)
            path = Path(self._input_path(item))
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            label = path.name or str(path)
            matching = selected[path.absolute()]
            if matching:
                hands = sum(file.hands for file in matching)
                rejected = sum(file.state is FileState.REJECTED for file in matching)
                skipped = sum(file.state is FileState.SKIPPED for file in matching)
                label += _(" · %d hands") % hands
                if rejected:
                    label += _(" · %d rejected") % rejected
                if skipped:
                    label += _(" · %d skipped") % skipped
                if not rejected and not skipped:
                    label += _(" · Validated")
                codes = sorted({finding.code for file in matching for finding in file.findings})
                item.setToolTip(str(path) + ("\n" + ", ".join(codes) if codes else ""))
            else:
                item.setToolTip(str(path))
            item.setText(label)

    def _expand_selected_folders(self, preview: PreviewResult) -> None:
        paths = [Path(self._input_path(self.inputs.item(i))).absolute() for i in range(self.inputs.count())]
        selected = set(paths)
        source_paths = {source.path.absolute() for source in preview.items}
        roots: dict[Path, tuple[Path, set[Path]]] = {
            path: (path.resolve(), set()) for path in paths if path not in source_paths and path.is_dir()
        }
        roots.update({path: entry for path, entry in self._folder_selections.items() if entry[1] & selected})
        children: dict[Path, set[Path]] = {root: set() for root in roots}
        for source in preview.items:
            path = source.path.absolute()
            if source.reason == "inventory.link_outside_selection":
                continue
            for parent in path.parents:
                if parent in roots and Path(os.path.realpath(path)).is_relative_to(roots[parent][0]):
                    children[parent].add(path)
                    break
        owners = {child: root for root, (_real, previous) in roots.items()
                  if previous and previous <= selected for child in previous}
        expanded, emitted = [], set()
        for path in paths:
            if path in children and children[path]:
                expanded.extend(sorted(children[path]))
                emitted.add(path)
            elif path in owners:
                root = owners[path]
                if root not in emitted:
                    expanded.extend(sorted(children[root] or roots[root][1]))
                    emitted.add(root)
            else:
                expanded.append(path)
        self._folder_selections = {
            root: (real, previous if previous and not previous <= selected else children[root] or previous)
            for root, (real, previous) in roots.items()
            if children[root] or previous
        }
        if expanded != paths:
            self._replace_expanded_inputs(expanded)

    def _replace_expanded_inputs(self, expanded: list[Path]) -> None:
        self.inputs.blockSignals(True)
        self.inputs.clear()
        for path in dict.fromkeys(expanded):
            self._add_input(str(path))
        if self.inputs.count():
            self.inputs.setCurrentRow(0)
        self.inputs.blockSignals(False)

    def _preview_paths(self) -> list[Path]:
        """Keep folder boundaries when refreshing or pruning expanded selections."""
        paths = {Path(self._input_path(self.inputs.item(i))).absolute() for i in range(self.inputs.count())}
        result = set(paths)
        for root, (real_root, children) in self._folder_selections.items():
            selected = children & paths
            if not selected:
                continue
            result.difference_update(selected)
            if root.resolve() != real_root:
                raise ValueError("Folder changed")
            if selected == children:
                result.add(root)
            else:
                for child in selected:
                    resolved = child.resolve()
                    if not resolved.is_relative_to(real_root):
                        raise ValueError("Folder link changed")
                    result.add(child)
        return sorted(result)

    def _remove(self) -> None:
        row = self.inputs.currentRow()
        if row >= 0:
            self.inputs.takeItem(row)
            self._settings_changed()

    def _settings_changed(self, *_args) -> None:
        self._invalidate()
        if self.inputs.count() and not self._closing:
            self._refresh.start()

    def _profile_changed(self) -> None:
        self.room.setEnabled(self.profile.currentData() == Profile.DEVELOPER_FIXTURE)
        self._shift_changed()

    def _shift_changed(self, *_args) -> None:
        contributor = self.profile.currentData() == Profile.CONTRIBUTOR
        self.shift_weeks.setEnabled(contributor and self.custom_shift.isChecked())
        reuse = (provisional.capture(self._preview) or self._reuse or self._active_reuse) if contributor else None
        if self._active is not None:
            if self._kind != "preview":
                return
            self._supersede_preview()
        self._invalidate()
        self._reuse = reuse
        if self.inputs.count() and not self._closing:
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
        self.destination_hint.setVisible(bool(self.destination.text().strip())
                                         and not self._valid_destination(self.destination.text()))
        self._update_controls()

    def _invalidate(self) -> None:
        if self._active is not None and self._kind == "preview":
            self._supersede_preview()
        self._refresh.stop()
        self._reuse = None
        self._visible_content = ""
        self._visible_insertions = None
        self._reset_change_navigation([])
        self.approve.setChecked(False)
        self.reveal.setChecked(False)
        self.original.hide()
        self.masked.clear()
        self.original.clear()
        self.report.clear()
        self.retained_summary.clear()
        self.retained_scroll.hide()
        self._input_statuses()
        self.pages.setCurrentIndex(0)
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
        contributor = self.profile.currentData() == Profile.CONTRIBUTOR
        exporting = self.pages.currentIndex() == 1
        self.preview_area.setCurrentIndex(int(bool(self.inputs.count()) or self._preview is not None))
        self.report_toggle.setVisible(self._preview is not None)
        self.report.setVisible(self._preview is not None and self.report_toggle.isChecked())
        self.hand_hint.setVisible(not self._compact or not getattr(self, "_hand_hint_optional", False))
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
        self.room_row.setVisible(not contributor)
        self.custom_shift.setVisible(contributor)
        self.shift_weeks.setVisible(contributor and self.custom_shift.isChecked())
        self.try_sample.setVisible(not self.inputs.count())
        self.remove.setEnabled(not busy and self.inputs.currentRow() >= 0)
        edit_shift = not busy or (self._kind == "preview" and self._active_reuse is not None)
        self.custom_shift.setEnabled(edit_shift and self.profile.currentData() == Profile.CONTRIBUTOR)
        self.shift_weeks.setEnabled(edit_shift and self.profile.currentData() == Profile.CONTRIBUTOR
                                    and self.custom_shift.isChecked())
        self.review.setEnabled(not busy and self.inputs.count() > 0)
        self.progress.setVisible(busy)
        self.cancel.setVisible(busy)
        self.review.setVisible(not exporting and not busy and bool(self.inputs.count())
                               and (self._preview is None or not self._preview.report.ready))
        self.review.setText(_("Refresh preview") if self._preview is not None else _("Build preview"))
        self.review_export.setVisible(not exporting and self._preview is not None and self._preview.report.ready
                                      and not busy)
        self.review_export.setEnabled(not busy and self._preview is not None and self._preview.report.ready)
        self.back_to_preview.setVisible(exporting)
        self.back_to_preview.setEnabled(not busy)
        self.save.setVisible(exporting)
        self.package.setVisible(exporting and contributor)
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
            and exporting
            and self._preview is not None
            and self._preview.report.ready
            and self.approve.isChecked()
            and self._valid_destination(self.destination.text())
        )
        self.review.setDefault(not exporting and self._preview is None and not busy)
        self.review_export.setDefault(not exporting and self._preview is not None
                                      and self._preview.report.ready and not busy)
        self.save.setDefault(exporting and self.save.isEnabled())

    def _start_preview(self) -> None:
        if self._active is not None or not self.inputs.count():
            return
        reuse = self._reuse
        self._invalidate()
        try:
            paths = self._preview_paths()
        except (OSError, RuntimeError, ValueError):
            self.status.setText(_("A source changed. Build a new preview."))
            return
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
        self._cancel_requested = False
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
        if kind == "preview" and self._cancel_requested:
            self._retire(job)
            self._invalidate()
            self.status.setText(_("Processing cancelled. Retry the preview."))
        elif kind == "preview" and isinstance(result, PreviewResult) and not result.report.cancelled:
            self._preview_job, self._preview = job, result
            self._display_report(result)
        else:
            self._finish_output(job, kind, result)
        self._update_controls()
        if self._closing:
            self.close()

    def _finish_output(self, job: QtBatchJob, kind: str, result: PreviewResult | BatchReport | PackageResult) -> None:
        self._retire(job)
        if kind == "preview":
            self._invalidate()
        if isinstance(result, BatchReport) and result.cancelled:
            self.status.setText(_("Processing cancelled."))
        elif kind == "package" and isinstance(result, PackageResult):
            self.status.setText(_("Private package saved to %s") % result.path)
            self.offer_text.setPlainText(result.offer_text)
            self.offer_text.setVisible(bool(result.offer_text))
            if result.offer_text:
                self.pages.setCurrentIndex(1)
        elif kind == "save" and isinstance(result, BatchReport):
            self.status.setText(_("Saved locally to %s") % self.destination.text())
            self.approve.setChecked(False)
        else:
            self.status.setText(_("Processing cancelled or incomplete."))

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
        self._expand_selected_folders(preview)
        self._input_statuses(preview)
        rows = []
        states = {
            "validated": _("Validated"),
            "rejected": _("Rejected"),
            "skipped": _("Skipped"),
        }
        paths = {item.ordinal: item.path.name for item in preview.items}
        reasons = {item.ordinal: item.reason for item in preview.items}
        for file in report.files:
            codes = ", ".join(finding.code for finding in file.findings)
            state = states.get(file.state.value, file.state.value)
            rows.append(
                f"{file.ordinal}. {paths.get(file.ordinal, '—')} · {file.room or '—'} · {state} · {file.hands} — {codes}"
            )
            if file.state in (FileState.REJECTED, FileState.SKIPPED):
                rows.append(self._source_guidance(reasons.get(file.ordinal, "")))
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
            self.retained_summary.setText(rows[-2])
            self.retained_scroll.show()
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
        self._set_report_state(report.ready)

    @staticmethod
    def _source_guidance(reason: str) -> str:
        if reason == "inventory.duplicate_content":
            return _("Remove the duplicate file and retry.")
        if reason in ("inventory.unreadable", "inventory.undecodable", "inventory.not_regular_file"):
            return _("Check the file permissions or choose a readable copy, then retry.")
        if reason == "inventory.empty":
            return _("Choose a file containing complete hands, then retry.")
        return _("Remove this file or choose a complete history in a supported format, then retry.")

    def _set_report_state(self, ready: bool) -> None:
        if ready:
            self.status.setText(_("Preview ready for review."))
        else:
            self.report_toggle.setChecked(True)
            self.status.setText(_("Preview has blocking checks. Open the privacy report to review affected files."))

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
        self._reset_change_navigation([])
        self._visible_content = ""
        self._visible_insertions = None
        self.masked.clear()
        self.original.clear()
        self.original.hide()
        if self.files.currentIndex() < 0:
            return
        ordinal = self.files.currentData()
        if self._preview is None:
            self._show_provisional(ordinal)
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
            self._visible_content = content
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
                    self._visible_insertions = insertions
                    self._highlight_page(ordinal, content, insertions)
                    self.original.setPlainText(original)
                    self.original.show()
            self._update_controls()
        except OSError:
            self._invalidate()
            self.status.setText(_("The local preview could not be read. Build a new preview."))
            self.approve.setChecked(False)
            self.approve.setEnabled(False)

    def _show_provisional(self, ordinal) -> None:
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
        self._hand_hint_optional = indexed and self._preview is not None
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

    def _redraw_preview(self, *_args) -> None:
        position = self.masked.cursorForPosition(QPoint(0, 0)).position()
        insertions = self._visible_insertions or []
        position -= sum(offset + index < position for index, offset in enumerate(insertions))
        self._show_file()
        insertions = self._visible_insertions or []
        aligned_position = position + sum(offset <= position for offset in insertions)
        document = self.masked.document()
        block = document.findBlock(min(aligned_position, max(0, document.characterCount() - 1)))
        if block.isValid():
            line = block.layout().lineForTextPosition(max(0, aligned_position - block.position()))
            visual_line = line.lineNumber() if line.isValid() else 0
            self.masked.verticalScrollBar().setValue(block.firstLineNumber() + visual_line)
        if self.reveal.isChecked():
            self._sync_review_scroll(self.original, self.masked.verticalScrollBar().value())

    def _refresh_highlight(self, *_args) -> None:
        ordinal = self.files.currentData()
        if ordinal is not None:
            self._highlight_page(ordinal, self._visible_content, self._visible_insertions)
        else:
            self.masked.setExtraSelections([])
            self._reset_change_navigation([])

    def _reset_change_navigation(self, positions: list[int]) -> None:
        self._change_positions = sorted(set(positions))
        self._change_index = -1
        self._update_change_navigation()

    def _update_change_navigation(self) -> None:
        self.previous_change.setEnabled(self._change_index > 0)
        self.next_change.setEnabled(self._change_index + 1 < len(self._change_positions))

    def _navigate_change(self, step: int) -> None:
        index = self._change_index + step
        if not 0 <= index < len(self._change_positions):
            return
        self._change_index = index
        cursor = self.masked.textCursor()
        cursor.setPosition(self._change_positions[index])
        self.masked.setTextCursor(cursor)
        self.masked.ensureCursorVisible()
        self._update_change_navigation()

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
        self._reset_change_navigation([selection.cursor.selectionStart() for selection in selections])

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
            self._cancel_requested = True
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
            self._add_input(path)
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
            or self.pages.currentIndex() != 1
            or self._preview is None
            or not self._preview.report.ready
            or not self.approve.isChecked()
            or not self._valid_destination(self.destination.text())
        ):
            return
        try:
            job = QtBatchJob.start_save(self._preview, Path(self.destination.text().strip()).expanduser(), parent=self)
        except BatchError:
            self.status.setText(_("Could not start saving."))
            return
        self._watch(job, "save")
        self.approve.setChecked(False)

    def _valid_destination(self, text: str) -> bool:
        if not text.strip():
            return False
        try:
            path = Path(text.strip()).expanduser()
            return (path.is_absolute() and path.parent.is_dir() and not path.exists() and not path.is_symlink()
                    and not any(path.resolve().is_relative_to(root) for root, _ in self._folder_selections.values()))
        except (OSError, RuntimeError, ValueError):
            return False

    def _package(self) -> None:
        if self._active is not None or self.pages.currentIndex() != 1:
            return
        if self._preview is None or not self._preview.report.ready or not self.approve.isChecked():
            return
        if self._preview.options.profile is not Profile.CONTRIBUTOR:
            return
        from fpdb_3_legacy.hh_package_dialog import PackageSelectionDialog

        preview = self._preview
        selection = PackageSelectionDialog(preview, self)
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
        if not self._confirm_package(destination, preview):
            return
        try:
            job = QtBatchJob.start_package(
                preview, selection.selections(), destination, descriptors=selection.descriptors(), parent=self
            )
        except BatchError:
            self.status.setText(_("Could not start the private package. Choose a new destination."))
            return
        self.offer_text.clear()
        self.offer_text.hide()
        self._watch(job, "package")
        self.approve.setChecked(False)

    def _confirm_package(self, destination: Path, preview: PreviewResult) -> bool:
        if not self._valid_destination(str(destination)):
            self.approve.setChecked(False)
            QMessageBox.warning(self, _("Confirm private ZIP"), self.destination_hint.text())
            return False
        if QMessageBox.question(
            self, _("Confirm private ZIP"), _("Create the private ZIP at the selected destination?")
        ) != QMessageBox.StandardButton.Yes:
            self.approve.setChecked(False)
            return False
        if self._active is not None or self._preview is not preview:
            return False
        return preview.report.ready and self.approve.isChecked() and self.pages.currentIndex() == 1

    def reject(self) -> None:
        self.close()

    def closeEvent(self, event) -> None:
        self._refresh.stop()
        self.reveal.setChecked(False)
        self.original.clear()
        self.original.hide()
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
