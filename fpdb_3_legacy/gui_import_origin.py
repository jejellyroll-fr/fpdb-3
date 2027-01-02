"""Offline origin selection and preview for a single manual history file."""

from pathlib import Path

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, native_room_names
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.import_origin_preview import (
    MAX_PREVIEW_CHARACTERS,
    PreviewCancelled,
    PreviewStatus,
    preview_stars_origins,
)
from fpdb_3_legacy.import_source_revision import MAX_PREVIEW_FILE_BYTES, file_stamp, read_preview_source

MAX_FILE_BYTES = MAX_PREVIEW_FILE_BYTES


def _decode_preview(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return (data[:-1] if len(data) % 2 else data).decode("utf-16")
    for encoding in ("utf-8-sig", "cp1252", "iso-8859-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("Unsupported preview encoding")


def _issue_details():
    details = QPlainTextEdit()
    details.setReadOnly(True)
    details.setMaximumHeight(130)
    details.setAccessibleName(_("Preview issues"))
    details.hide()
    return details


def _scrolling_body(layout):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    body = QWidget()
    body_layout = QVBoxLayout(body)
    scroll.setWidget(body)
    layout.addWidget(scroll, 1)
    return body_layout


class OriginPreviewThread(QThread):  # pylint: disable=too-many-instance-attributes
    def __init__(self, path, config, declaration, parent=None):
        super().__init__(parent)
        self.path = path
        self.config = config
        self.declaration = declaration
        self.result = None
        self.stamp = None
        self.failed = False
        self.too_large = False

    def run(self):
        try:
            self.stamp, data = read_preview_source(self.path)
            text = _decode_preview(data)
            if len(text) > MAX_PREVIEW_CHARACTERS:
                self.too_large = True
                return
            self.result = preview_stars_origins(
                text, self.config, self.declaration, cancelled=self.isInterruptionRequested
            )
            if file_stamp(self.path) != self.stamp:
                self.result = None
                self.failed = True
        except PreviewCancelled:
            self.result = None
        except OverflowError:
            self.too_large = True
            self.result = None
        except (OSError, UnicodeError, ValueError, TypeError):
            self.result = None
            self.failed = True
        except Exception:  # noqa: BLE001 - prevent parser details escaping the worker
            self.result = None
            self.failed = True


class ImportOriginDialog(QDialog):  # pylint: disable=too-many-instance-attributes
    """A selection is returned only after a successful, current preview."""

    def __init__(self, path, config, parent=None):
        super().__init__(parent)
        self.path = Path(path)
        self.config = config
        self.worker = None
        self.declaration = None
        self.stamp = None
        self._closing = False
        self._preview_current = False
        self._selection_revision = 0
        self.setWindowTitle(_("Preview import origin"))
        self.resize(640, 480)
        layout = QVBoxLayout(self)
        body_layout = _scrolling_body(layout)
        self.form = QFormLayout()
        body_layout.addLayout(self.form)
        self.mode = QComboBox()
        self.mode.addItem(_("Automatic detection"), "auto")
        self.mode.addItem(_("Declared native room"), "native")
        self.mode.addItem(_("Converted history"), "converted")
        self.form.addRow(_("Origin mode"), self.mode)
        self.room = QComboBox()
        self.room.addItem(_("Select a room"), None)
        for room in sorted(native_room_names()):
            self.room.addItem(room, room)
        self.form.addRow(_("Native room"), self.room)
        self.original_room = QLineEdit()
        self.original_room.setMaxLength(100)
        self.form.addRow(_("Original room"), self.original_room)
        self.producer = QLineEdit()
        self.producer.setMaxLength(100)
        self.form.addRow(_("Converter (optional)"), self.producer)
        self._add_conversion_identity()
        self.preview_button = QPushButton(_("Preview"))
        body_layout.addWidget(self.preview_button)
        self.status = QLabel(_("Choose an origin mode, then preview this file."))
        self.status.setWordWrap(True)
        body_layout.addWidget(self.status)
        self.details = _issue_details()
        body_layout.addWidget(self.details)
        note = QLabel(_("Stored duplicates are checked during import. Converted histories require original ID evidence."))
        note.setWordWrap(True)
        body_layout.addWidget(note)
        body_layout.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(self.buttons)
        # Native macOS styles may skip buttons and selectors during Tab navigation.
        for control_type in (QAbstractButton, QComboBox, QLineEdit):
            for control in self.findChildren(control_type):
                control.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._connect_controls()
        self._selection_changed()

    def _add_conversion_identity(self):
        self.network = QLineEdit()
        self.network.setMaxLength(100)
        self.form.addRow(_("Original network (optional)"), self.network)
        self.namespace = QLineEdit()
        self.namespace.setMaxLength(100)
        self.form.addRow(_("Original ID namespace"), self.namespace)
        self.original_ids = QCheckBox(_("Converted IDs are the original room hand IDs"))
        self.form.addRow(self.original_ids)

    def _connect_controls(self):
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(_("OK"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(_("Cancel"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.preview_button.clicked.connect(self._start_preview)
        self.mode.currentIndexChanged.connect(self._selection_changed)
        self.room.currentIndexChanged.connect(self._selection_changed)
        self.original_room.textChanged.connect(self._conversion_identity_changed)
        self.producer.textChanged.connect(self._conversion_identity_changed)
        self.network.textChanged.connect(self._conversion_identity_changed)
        self.namespace.textChanged.connect(self._conversion_identity_changed)
        self.original_ids.toggled.connect(self._selection_changed)

    def _conversion_identity_changed(self, *_args):
        self.original_ids.setChecked(False)
        self._selection_changed()

    def _selection(self):
        mode = self.mode.currentData()
        if mode == "native" and self.room.currentData():
            return SourceDeclaration(self.room.currentData(), SourceKind.NATIVE)
        if (mode == "converted" and self.original_room.text().strip() and self.namespace.text().strip()
                and self.original_ids.isChecked()):
            return SourceDeclaration(
                self.original_room.text().strip(), SourceKind.CONVERTED, producer=self.producer.text().strip() or None,
                network=self.network.text().strip() or None, id_namespace=self.namespace.text().strip(),
                preserves_source_ids=True,
            )
        return None

    def _selection_changed(self, *_args):
        self._selection_revision += 1
        if self.worker is not None:
            self.worker.requestInterruption()
        self._preview_current = False
        self.stamp = None
        self.declaration = None
        mode = self.mode.currentData()
        self.room.setEnabled(mode == "native")
        self.original_room.setEnabled(mode == "converted")
        self.producer.setEnabled(mode == "converted")
        self.network.setEnabled(mode == "converted")
        self.namespace.setEnabled(mode == "converted")
        self.original_ids.setEnabled(mode == "converted")
        self.form.setRowVisible(self.room, mode == "native")
        self.form.setRowVisible(self.original_room, mode == "converted")
        self.form.setRowVisible(self.producer, mode == "converted")
        self.form.setRowVisible(self.network, mode == "converted")
        self.form.setRowVisible(self.namespace, mode == "converted")
        self.form.setRowVisible(self.original_ids, mode == "converted")
        ready = mode == "auto" or self._selection() is not None
        self.preview_button.setEnabled(ready and self.worker is None)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        self.details.clear()
        self.details.hide()
        self.status.setText(_("Choose an origin mode, then preview this file."))

    def _start_preview(self):
        if self.worker is not None:
            return
        self.worker = OriginPreviewThread(self.path, self.config, self._selection(), self)
        self.worker.selection_revision = self._selection_revision
        for control in (self.mode, self.room, self.original_room, self.producer, self.network, self.namespace,
                        self.original_ids, self.preview_button):
            control.setEnabled(False)
        self.status.setText(_("Reading the preview…"))
        self.worker.finished.connect(self._preview_finished)
        self.worker.start()

    def _preview_finished(self):
        worker, self.worker = self.worker, None
        if worker is None:
            return
        current_selection = worker.selection_revision == self._selection_revision
        if self._closing:
            worker.deleteLater()
            super().reject()
            return
        self._selection_changed()
        self.mode.setEnabled(True)
        if not current_selection:
            self.status.setText(_("The selection changed. Preview it again before continuing."))
        elif worker.too_large:
            self.status.setText(_("This file exceeds the preview size limit. Split it into smaller files first."))
        elif worker.failed or worker.result is None:
            self.status.setText(_("The preview could not be completed. Check the file and try again."))
        else:
            counts = worker.result.counts
            labels = {
                PreviewStatus.CONFIRMED: _("Confirmed"),
                PreviewStatus.DECLARED: _("Declared"),
                PreviewStatus.AMBIGUOUS: _("Ambiguous"),
                PreviewStatus.CONFLICTING: _("Conflicting"),
                PreviewStatus.UNSUPPORTED: _("Unsupported"),
                PreviewStatus.DUPLICATE: _("Duplicates"),
            }
            self.status.setText("\n".join(f"{labels[status]}  {counts[status.value]}" for status in PreviewStatus))
            issues = [
                hand
                for hand in worker.result.hands
                if hand.status in (PreviewStatus.CONFLICTING, PreviewStatus.UNSUPPORTED)
            ]
            explanations = {
                "conflicting_evidence": _("The declared room conflicts with an explicit header."),
                "conflicting_identity": _("The hand identity conflicts with another hand."),
                "conversion_requires_storage": _("Converted identity storage is unavailable."),
            }
            if issues:
                lines = [
                    _("Hand {number} · {reason}").format(
                        number=hand.ordinal,
                        reason=explanations.get(hand.reason, _("The history or declaration is unsupported.")),
                    )
                    for hand in issues[:100]
                ]
                if len(issues) > 100:
                    lines.append(_("Additional issues are not shown."))
                self.details.setPlainText("\n".join(lines))
                self.details.show()
            valid = bool(worker.result.hands) and not counts["conflicting"] and not counts["unsupported"]
            self._preview_current = valid
            self.declaration = worker.declaration
            self.stamp = worker.stamp
            self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(valid)
        worker.deleteLater()

    def accept(self):
        if not self._preview_current or self.worker is not None:
            return
        try:
            unchanged = file_stamp(self.path) == self.stamp
        except (OSError, ValueError, OverflowError):
            unchanged = False
        if not unchanged:
            self._selection_changed()
            self.status.setText(_("The file changed. Preview it again before continuing."))
            return
        super().accept()

    def reject(self):
        if self.worker is not None:
            self._closing = True
            self.worker.requestInterruption()
            self.status.setText(_("Cancelling preview…"))
            return
        super().reject()
