"""Tools > Anonymize Hand Histories: the window over the batch anonymizer (#1630, #1631).

Four steps: choose the source files, choose the privacy settings, review the
masked copies and what was found in them, then save them or make a local
package for a private contribution. Nothing is imported into a database,
originals are never written to, and nothing is sent or copied anywhere.

The work itself happens elsewhere: the preview and the package run in the
worker process behind :class:`~fpdb_3_legacy.hh_batch.qt_job.QtBatchJob`, whose
signals drive the window; the save and the source listing run in a thread. The
listing only identifies each file's room: no hand is parsed in this process,
and the worker scans the files again as part of the batch. The GUI thread never
waits for any of them. :class:`BatchServices` is the seam the tests replace.

Two rules of the window:

* what the user approved is exactly what gets exported. Changing the sources,
  the profile, the Hero or the pseudonym mapping throws the preview away;
  changing the destination withdraws the approval;
* source text and real names are shown only on an explicit request on the
  Review step, and are dropped again as soon as the user leaves it. Nothing
  private is logged.
"""

# One window and its pages, kept in one place.
# pylint: disable=too-many-lines

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchOptions,
    BatchReport,
    FileResult,
    FileState,
    Finding,
    InputStatus,
    PackageResult,
    PreviewResult,
    Profile,
    Progress,
    Selection,
    Severity,
    SourceItem,
)
from fpdb_3_legacy.hh_batch.messages import CATEGORY_LABELS, FINDING_TEXTS, GAME_LABELS
from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.responsive_layout import ResponsiveSplitter, fit_window, wrap_in_scroll

log = get_logger("hh_batch_dialog")

POLL_INTERVAL_MS = 100
#: The most of one file the Review step loads: enough to read, small enough to stay responsive.
PREVIEW_LIMIT = 200_000
#: Below this width the original and the masked copy are stacked.
STACK_BELOW = 760
STEP_SOURCES, STEP_SETTINGS, STEP_REVIEW, STEP_EXPORT = range(4)

_STEP_TITLES = (N_("1. Sources"), N_("2. Privacy"), N_("3. Review"), N_("4. Export"))

_STATUS_LABELS = {
    InputStatus.SUPPORTED: N_("Supported"),
    InputStatus.UNSUPPORTED: N_("Not supported"),
    InputStatus.DUPLICATE: N_("Duplicate file"),
    InputStatus.UNREADABLE: N_("Unreadable"),
    InputStatus.EMPTY: N_("Empty"),
}
_STATE_LABELS = {
    FileState.VALIDATED: N_("Validated"),
    FileState.REJECTED: N_("Rejected"),
    FileState.SKIPPED: N_("Skipped"),
}
_SEVERITY_LABELS = {
    Severity.BLOCKER: N_("Blocking"),
    Severity.WARNING: N_("Warning"),
    Severity.INFO: N_("Information"),
}
_SEVERITY_ORDER = {Severity.BLOCKER: 0, Severity.WARNING: 1, Severity.INFO: 2}
_STAGE_LABELS = {
    "scan": N_("Reading the files"),
    "identity": N_("Assigning pseudonyms"),
    "transform": N_("Masking"),
    "validate": N_("Checking the poker content"),
    "save": N_("Saving"),
}

#: What is said of a code FINDING_TEXTS does not know, by its ``area.`` prefix.
_AREA_TEXTS = {
    "inventory": (
        N_("This input could not be taken into the batch."),
        N_("Check the file, or remove it from the selection."),
    ),
    "identity": (
        N_("The players could not be told apart with certainty."),
        N_("Check the Hero name on the Privacy step, then preview again."),
    ),
    "privacy": (
        N_("Something in the file may still identify a person or a game."),
        N_("Remove the file from the selection, or report the format without sharing the file."),
    ),
    "integrity": (
        N_("The masked copy does not replay like the original."),
        N_("Remove the file from the selection. Do not share a copy of it."),
    ),
    "save": (
        N_("The copies could not be saved."),
        N_("Check the destination folder and the free disk space, then retry."),
    ),
    "worker": (
        N_("The processing stopped before it finished."),
        N_("Retry. If it fails again, process fewer files at once."),
    ),
    "package": (
        N_("The package could not be made."),
        N_("Change the selection or the destination, then retry."),
    ),
}
_UNKNOWN_TEXT = (
    N_("The batch reported a problem."),
    N_("Retry, or remove the file concerned from the selection."),
)


def _game_name(code: str) -> str:
    """The translated name of a converter's game code, or the code itself."""
    return _(GAME_LABELS[code]) if code in GAME_LABELS else code


def _category(key: str) -> str:
    """The translated name of a masked or retained category, or its key."""
    return _(CATEGORY_LABELS[key]) if key in CATEGORY_LABELS else key


def describe_finding(code: str, params: Any = None) -> tuple[str, str]:
    """The translated message and remedy of ``code``.

    ``params`` holds counts and field names only, so they are safe to show.
    """
    message, remedy = FINDING_TEXTS.get(code) or _AREA_TEXTS.get(code.split(".", 1)[0], _UNKNOWN_TEXT)
    details = [code, *(f"{key}: {value}" for key, value in sorted((params or {}).items()))]
    return f"{_(message)} [{', '.join(details)}]", _(remedy)


def _finding_line(finding: Finding) -> str:
    """One finding as a line of the list: severity, place, problem, remedy."""
    message, remedy = describe_finding(finding.code, finding.params)
    if finding.file_ordinal is not None and finding.hand_ordinal is not None:
        place = _("File {file}, hand {hand}").format(file=finding.file_ordinal, hand=finding.hand_ordinal)
    elif finding.file_ordinal is not None:
        place = _("File {file}").format(file=finding.file_ordinal)
    else:
        place = _("Whole batch")
    return _("{severity} — {place}: {message}\nWhat to do: {remedy}").format(
        severity=_(_SEVERITY_LABELS[finding.severity]),
        place=place,
        message=message,
        remedy=remedy,
    )


def all_findings(report: BatchReport) -> list[Finding]:
    """Batch findings and per-file findings, each shown once, blockers first."""
    findings = [*report.findings, *(finding for result in report.files for finding in result.findings)]
    unique: list[Finding] = []
    for finding in findings:
        if finding not in unique:
            unique.append(finding)
    return sorted(unique, key=lambda f: (_SEVERITY_ORDER[f.severity], f.file_ordinal or 0, f.hand_ordinal or 0))


def read_preview_text(path: Path, limit: int = PREVIEW_LIMIT) -> str:
    """The beginning of a history file, for display only."""
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    truncated = len(raw) > limit
    raw = raw[:limit]
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", errors="replace")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
    if truncated:
        text += "\n" + _("[Only the beginning of the file is shown.]")
    return text


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def destination_problem(text: str, sources: Sequence[Path]) -> str:  # pylint: disable=too-many-return-statements
    """Why ``text`` cannot receive the copies, or "" when it can.

    The copies are published into a folder that does not exist yet.
    """
    if not text.strip():
        return _("Choose a new folder for the anonymized copies.")
    path = Path(text.strip()).expanduser()
    if not path.is_absolute():
        return _("Give the full path of the destination folder.")
    try:
        resolved = path.resolve()
        if any(_inside(resolved, source.resolve()) for source in sources):
            return _("The destination must be outside the selected sources.")
        if path.exists() or path.is_symlink():
            return _("This folder already exists. Give the name of a new folder.")
        if not path.parent.is_dir():
            return _("The parent folder of the destination does not exist.")
    except (OSError, RuntimeError):
        return _("This destination cannot be read.")
    return ""


def fresh_folder(parent: Path, name: str = "anonymized-hands") -> Path:
    """A folder of ``parent`` that does not exist yet."""
    candidate = parent / name
    number = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = parent / f"{name}-{number}"
        number += 1
    return candidate


#: Widgets that carry their attribute name as ``objectName``.
_NAMED_WIDGETS = (
    "add_files_button",
    "add_folder_button",
    "remove_button",
    "destination_button",
    "preview_button",
    "cancel_button",
    "save_button",
    "profile_combo",
    "hero_edit",
    "progress_bar",
    "reveal_check",
)

#: Captions of the descriptors an offer text may carry, by ``package.DESCRIPTOR_CHOICES`` key.
_DESCRIPTOR_LABELS = {
    "room": N_("Room"),
    "game": N_("Game"),
    "format": N_("Format"),
    "limit": N_("Betting limit"),
    "stakes": N_("Stakes"),
    "year": N_("Year"),
    "language": N_("Language"),
}
#: Descriptor values shown translated; the offer itself keeps the English value.
_DESCRIPTOR_VALUE_LABELS = {
    "tournament": N_("tournament"),
    "cash": N_("cash game"),
    "mixed": N_("mixed"),
    "micro stakes": N_("micro stakes"),
    "low stakes": N_("low stakes"),
    "mid stakes": N_("mid stakes"),
    "high stakes": N_("high stakes"),
}


class BatchServices:
    """What the window asks of the batch anonymizer; imported when first used."""

    def collect_inputs(self, paths: Sequence[Path]) -> list[SourceItem]:
        from fpdb_3_legacy.hh_batch.inventory import collect_inputs

        return collect_inputs(paths)

    def room_capabilities(self) -> dict[str, Any]:
        from fpdb_3_legacy.hh_batch.inventory import room_capabilities

        return room_capabilities()

    def start_preview(self, paths: Sequence[Path], options: BatchOptions) -> Any:
        from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

        return QtBatchJob.start_preview(paths, options)

    def start_package(
        self,
        preview: PreviewResult,
        selections: Sequence[Selection],
        destination_zip: Path,
        *,
        descriptors: dict[str, str] | None = None,
    ) -> Any:
        from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

        return QtBatchJob.start_package(preview, selections, destination_zip, descriptors=descriptors)

    def package_choices(self) -> tuple[Iterable[str], Mapping[str, Sequence[str]]]:
        """The collection codes, and the closed list of values an offer may carry."""
        from fpdb_3_legacy.hh_batch.package import CASE_CODES, DESCRIPTOR_CHOICES

        return CASE_CODES, DESCRIPTOR_CHOICES

    def list_hands(self, preview: PreviewResult, file_ordinal: int) -> Sequence[Any]:
        from fpdb_3_legacy.hh_batch.package import list_hands

        return list_hands(preview, file_ordinal)

    def privacy_report(self, report: BatchReport, selections: Sequence[Selection] = ()) -> str:
        from fpdb_3_legacy.hh_batch.report import privacy_report

        return privacy_report(report, selections)


class _Task:
    """A function run in a thread; the window polls :meth:`done` and reads the outcome."""

    def __init__(self, function: Callable[..., Any], *args: Any, daemon: bool = True) -> None:
        self.value: Any = None
        self.error: Exception | None = None
        self._thread = threading.Thread(target=self._run, args=(function, args), name="hh-batch", daemon=daemon)
        self._thread.start()

    def _run(self, function: Callable[..., Any], args: tuple[Any, ...]) -> None:
        try:
            self.value = function(*args)
        except Exception as error:  # noqa: BLE001 - handed to the GUI thread, which reports its code
            self.error = error

    def done(self) -> bool:
        return not self._thread.is_alive()

    def join(self) -> None:
        self._thread.join()


def _scan_sources(services: BatchServices, paths: Sequence[Path]) -> tuple[list[SourceItem], dict[str, Any]]:
    """The inventory of the selection and what each room supports; runs off the GUI thread."""
    return services.collect_inputs(paths), services.room_capabilities()


def _error_code(error: Exception, fallback: str) -> tuple[str, Any]:
    """The finding code of a failure. The exception text may quote a path: never shown."""
    if isinstance(error, BatchError):
        return error.code, error.params
    return fallback, None


def _button(text: str, slot: Callable[..., Any]) -> QPushButton:
    button = QPushButton(text)
    # Enter in a text field must not press whichever button comes first.
    button.setAutoDefault(False)
    button.clicked.connect(slot)
    return button


def _wrapped(text: str = "", *, selectable: bool = False) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if selectable:
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard,
        )
    return label


def _text_view(name: str, *, monospace: bool = False) -> QPlainTextEdit:
    view = QPlainTextEdit()
    view.setReadOnly(True)
    view.setAccessibleName(name)
    view.setTabChangesFocus(True)
    view.setMinimumHeight(view.fontMetrics().height() * 6)
    if monospace:
        view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    return view


def _findings_list(name: str) -> QListWidget:
    widget = QListWidget()
    widget.setAccessibleName(name)
    widget.setWordWrap(True)
    widget.setTextElideMode(Qt.TextElideMode.ElideNone)
    widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    widget.setResizeMode(QListWidget.ResizeMode.Adjust)
    widget.setMinimumHeight(widget.fontMetrics().height() * 6)
    return widget


class HandHistoryAnonymizerDialog(QDialog):  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """The four steps of a batch anonymization."""

    def __init__(self, parent: QWidget | None = None, *, services: BatchServices | None = None) -> None:
        super().__init__(parent)
        self.services = services or BatchServices()
        self.sources: list[Path] = []
        self.items: tuple[SourceItem, ...] = ()
        self.capabilities: dict[str, Any] = {}
        self.preview: PreviewResult | None = None
        self.saved_report: BatchReport | None = None
        self.package_result: PackageResult | None = None

        self._ready_to_refresh = False
        self._scan: _Task | None = None
        self._job: Any = None  # the worker job being polled
        self._job_kind = ""  # "preview" or "package"
        self._preview_job: Any = None  # owns the staging directory of self.preview
        self._save: _Task | None = None
        self._cancelling = False
        self._close_requested = False
        self._retry: Callable[[], None] | None = None

        self.setWindowTitle(_("Anonymize Hand Histories"))

        self.tabs = QTabWidget()
        self.tabs.addTab(wrap_in_scroll(self._build_sources_page(), top_aligned=False), _(_STEP_TITLES[0]))
        self.tabs.addTab(wrap_in_scroll(self._build_settings_page()), _(_STEP_TITLES[1]))
        self.tabs.addTab(self._build_review_step(), _(_STEP_TITLES[2]))
        self.tabs.addTab(wrap_in_scroll(self._build_export_page(), top_aligned=False), _(_STEP_TITLES[3]))
        self.tabs.currentChanged.connect(self._on_step_changed)

        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs, 1)
        self._build_footer(layout)

        for name in _NAMED_WIDGETS:
            getattr(self, name).setObjectName(name)

        self.timer = QTimer(self)
        self.timer.setInterval(POLL_INTERVAL_MS)
        self.timer.timeout.connect(self._tick)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

        fit_window(self, 980, 760)
        self._ready_to_refresh = True
        self._fill_inventory()
        self._refresh()

    def _build_footer(self, layout: QVBoxLayout) -> None:
        """Status, progress and the buttons every step shares."""
        self.status_label = _wrapped()
        self.status_label.setAccessibleName(_("Status"))
        self.progress_bar = QProgressBar()
        self.progress_bar.setAccessibleName(_("Progress"))
        self.progress_bar.setVisible(False)

        self.cancel_button = _button(_("Cancel"), self.cancel)
        self.retry_button = _button(_("Retry"), self.retry)
        self.back_button = _button(_("Back"), self._go_back)
        self.preview_button = _button(_("Preview changes"), self.start_preview)
        self.next_button = _button(_("Next"), self._go_next)
        self.close_button = _button(_("Close"), self.close)

        buttons = QHBoxLayout()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.retry_button)
        buttons.addStretch(1)
        buttons.addWidget(self.back_button)
        buttons.addWidget(self.preview_button)
        buttons.addWidget(self.next_button)
        buttons.addWidget(self.close_button)

        layout.addWidget(self.status_label)
        layout.addWidget(self.progress_bar)
        layout.addLayout(buttons)

    # ------------------------------------------------------------------ pages

    def _build_sources_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(
            _wrapped(
                _(
                    "Everything happens on this computer. The original files are never changed, "
                    "no database is used and nothing is sent anywhere.",
                ),
            ),
        )

        self.add_files_button = _button(_("Add files…"), self.add_files)
        self.add_folder_button = _button(_("Add folder…"), self.add_folder)
        self.remove_button = _button(_("Remove"), self.remove_selected)
        self.clear_button = _button(_("Clear"), self.clear_sources)
        row = QHBoxLayout()
        for button in (self.add_files_button, self.add_folder_button, self.remove_button, self.clear_button):
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)

        self.source_list = QListWidget()
        self.source_list.setAccessibleName(_("Selected files and folders"))
        self.source_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.source_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        line = self.source_list.fontMetrics().height()
        self.source_list.setMinimumHeight(line * 4)
        self.source_list.setMaximumHeight(line * 8)
        layout.addWidget(self.source_list)

        self.inventory_label = _wrapped()
        layout.addWidget(self.inventory_label)

        self.inventory_table = QTableWidget(0, 5)
        self.inventory_table.setAccessibleName(_("Detected files"))
        self.inventory_table.setHorizontalHeaderLabels([_("No."), _("File"), _("Room"), _("Status"), _("Reason")])
        self.inventory_table.verticalHeader().setVisible(False)
        self.inventory_table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.inventory_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.inventory_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.inventory_table.setTabKeyNavigation(False)
        self.inventory_table.setWordWrap(True)
        header = self.inventory_table.horizontalHeader()
        for column in (0, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        for column in (1, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.inventory_table.setMinimumHeight(line * 8)
        layout.addWidget(self.inventory_table, 1)
        self.inventory_detail = _wrapped(selectable=True)
        layout.addWidget(self.inventory_detail)
        self.inventory_table.currentCellChanged.connect(self._show_input_detail)
        self.source_list.itemSelectionChanged.connect(self._refresh)
        return page

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        for box in (
            self._build_profile_box(),
            self._build_hero_box(),
            self._build_alias_box(),
            self._build_metadata_box(),
            self._build_destination_box(),
        ):
            layout.addWidget(box)
        self.settings_problem_label = _wrapped()
        layout.addWidget(self.settings_problem_label)

        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        self.room_combo.currentIndexChanged.connect(self._on_options_changed)
        self.hero_edit.textChanged.connect(self._on_options_changed)
        self.mapping_check.toggled.connect(self._on_options_changed)
        self.mapping_edit.textChanged.connect(self._on_options_changed)
        self.destination_edit.textChanged.connect(self._on_destination_changed)
        return page

    def _build_profile_box(self) -> QGroupBox:
        """The profile, and the room a developer fixture reads."""
        profile_box = QGroupBox(_("Profile"))
        profile_layout = QVBoxLayout(profile_box)
        self.profile_combo = QComboBox()
        self.profile_combo.setAccessibleName(_("Profile"))
        self.profile_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.profile_combo.setMinimumContentsLength(24)
        self.profile_combo.addItem(_("Contributor (recommended)"), Profile.CONTRIBUTOR.value)
        self.profile_combo.addItem(_("Developer fixture — not for sharing"), Profile.DEVELOPER_FIXTURE.value)
        self.profile_combo.setPlaceholderText(_("Choose a profile"))
        self.profile_note = _wrapped()
        fixture_note = _wrapped(
            _(
                "Developer fixture replaces only player names and account tokens. Hand and tournament numbers, "
                "table names, dates, times, stakes and chat are kept, so the games and the players can be traced.",
            ),
        )
        self.room_combo = QComboBox()
        self.room_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        room_label = _wrapped(_("Room of the developer fixture:"))
        room_label.setBuddy(self.room_combo)
        for widget in (self.profile_combo, self.profile_note, fixture_note, room_label):
            profile_layout.addWidget(widget)
        profile_layout.addWidget(self.room_combo, 0, Qt.AlignmentFlag.AlignLeft)
        return profile_box

    def _build_hero_box(self) -> QGroupBox:
        """The optional Hero override."""
        hero_box = QGroupBox(_("Hero"))
        hero_layout = QVBoxLayout(hero_box)
        hero_label = _wrapped(
            _(
                "The converter finds the Hero by itself. Type your screen name only if that is wrong or ambiguous; "
                "it stays on this computer.",
            ),
        )
        self.hero_edit = QLineEdit()
        self.hero_edit.setPlaceholderText(_("Automatic detection"))
        self.hero_edit.setAccessibleName(_("Hero screen name"))
        hero_label.setBuddy(self.hero_edit)
        hero_layout.addWidget(hero_label)
        hero_layout.addWidget(self.hero_edit)
        return hero_box

    def _build_alias_box(self) -> QGroupBox:
        """The pseudonym policy and the optional private mapping."""
        alias_box = QGroupBox(_("Pseudonyms"))
        alias_layout = QVBoxLayout(alias_box)
        alias_layout.addWidget(
            _wrapped(
                _(
                    "Your Hero is renamed “Hero”. Every other player gets one pseudonym, the same in every file "
                    "and game of the batch.",
                ),
            ),
        )
        self.mapping_check = QCheckBox(_("Keep a private mapping file"))
        alias_layout.addWidget(self.mapping_check)
        self.mapping_edit = QLineEdit()
        self.mapping_edit.setAccessibleName(_("Private mapping file"))
        self.mapping_button = _button(_("Choose…"), self.choose_mapping)
        alias_layout.addLayout(self._path_row(self.mapping_edit, self.mapping_button))
        alias_layout.addWidget(
            _wrapped(
                _(
                    "Optional. It reuses the same pseudonyms in later batches. It also undoes the anonymization: "
                    "keep it private, outside the destination, and never share it.",
                ),
            ),
        )
        return alias_box

    def _build_metadata_box(self) -> QGroupBox:
        """What the chosen profile masks and keeps."""
        metadata_box = QGroupBox(_("Metadata"))
        metadata_layout = QVBoxLayout(metadata_box)
        self.metadata_label = _wrapped()
        metadata_layout.addWidget(self.metadata_label)
        return metadata_box

    def _build_destination_box(self) -> QGroupBox:
        """Where the copies are published."""
        destination_box = QGroupBox(_("Destination"))
        destination_layout = QVBoxLayout(destination_box)
        destination_label = _wrapped(_("A new folder, outside the sources, that receives the anonymized copies:"))
        self.destination_edit = QLineEdit()
        self.destination_edit.setAccessibleName(_("Destination folder"))
        destination_label.setBuddy(self.destination_edit)
        self.destination_button = _button(_("Choose…"), self.choose_destination)
        self.destination_problem_label = _wrapped()
        destination_layout.addWidget(destination_label)
        destination_layout.addLayout(self._path_row(self.destination_edit, self.destination_button))
        destination_layout.addWidget(self.destination_problem_label)
        return destination_box

    @staticmethod
    def _path_row(edit: QLineEdit, button: QPushButton) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        row.addWidget(button)
        return row

    def _build_review_step(self) -> QWidget:
        """The scrolling review, with the approval always in sight below it."""
        step = QWidget()
        layout = QVBoxLayout(step)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(wrap_in_scroll(self._build_review_page(), top_aligned=False), 1)
        self.approve_check = QCheckBox(_("I reviewed the copies, the findings and what is kept"))
        self.approve_check.toggled.connect(self._refresh)
        layout.addWidget(self.approve_check)
        return step

    def _build_review_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.review_summary = _wrapped()
        layout.addWidget(self.review_summary)

        self.review_file_combo = QComboBox()
        self.review_file_combo.setAccessibleName(_("File to review"))
        self.review_file_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.review_file_combo.setMinimumContentsLength(20)
        layout.addWidget(self.review_file_combo)

        self.reveal_check = QCheckBox(_("Show the original text (stays on this computer)"))
        layout.addWidget(self.reveal_check)
        self.hero_result_label = _wrapped()
        layout.addWidget(self.hero_result_label)

        self.original_view = _text_view(_("Original text"), monospace=True)
        self.masked_view = _text_view(_("Masked copy"), monospace=True)
        self.original_pane = self._titled(_("Before (original)"), self.original_view)
        self.original_pane.setVisible(False)
        self.compare_splitter = ResponsiveSplitter(Qt.Orientation.Horizontal)
        self.compare_splitter.addWidget(self.original_pane)
        self.compare_splitter.addWidget(self._titled(_("After (masked copy)"), self.masked_view))
        self.compare_splitter.set_narrow_below(STACK_BELOW)
        self.compare_splitter.setChildrenCollapsible(False)
        # Turning from side by side to stacked restores the sizes of before the original was shown.
        self.compare_splitter.stacked_changed.connect(self._balance_comparison)
        layout.addWidget(self.compare_splitter, 3)

        findings_label = _wrapped(_("Findings:"))
        self.findings_list = _findings_list(_("Findings"))
        findings_label.setBuddy(self.findings_list)
        layout.addWidget(findings_label)
        layout.addWidget(self.findings_list, 2)

        self.categories_label = _wrapped()
        layout.addWidget(self.categories_label)
        self.risks_label = _wrapped()
        layout.addWidget(self.risks_label)

        self.review_file_combo.currentIndexChanged.connect(self._on_review_file_changed)
        self.reveal_check.toggled.connect(self._show_original)
        return page

    @staticmethod
    def _titled(title: str, widget: QWidget) -> QWidget:
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        label = _wrapped(title)
        label.setBuddy(widget)
        layout.addWidget(label)
        layout.addWidget(widget, 1)
        return pane

    def _build_export_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.export_summary = _wrapped()
        layout.addWidget(self.export_summary)
        self.save_button = _button(_("Save anonymized copies"), self.save_copies)
        layout.addWidget(self.save_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.save_result_label = _wrapped(selectable=True)
        layout.addWidget(self.save_result_label)
        self.report_view = _text_view(_("Privacy report"))
        self.report_view.setVisible(False)
        layout.addWidget(self.report_view, 1)

        self.package_note = _wrapped()
        layout.addWidget(self.package_note)
        self.package_box = QGroupBox(_("Private community contribution (optional)"))
        package_layout = QVBoxLayout(self.package_box)
        package_layout.addWidget(
            _wrapped(
                _(
                    "Choose validated files or whole hands for a local package to hand over privately. "
                    "Nothing is sent, published or copied to the clipboard.",
                ),
            ),
        )
        self.hand_tree = QTreeWidget()
        self.hand_tree.setAccessibleName(_("Files and hands of the package"))
        self.hand_tree.setHeaderHidden(True)
        self.hand_tree.setMinimumHeight(self.hand_tree.fontMetrics().height() * 7)
        package_layout.addWidget(self.hand_tree, 1)

        self._build_offer_options(package_layout)

        self.package_button = _button(_("Create package…"), self.create_package)
        package_layout.addWidget(self.package_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.package_result_label = _wrapped(selectable=True)
        package_layout.addWidget(self.package_result_label)
        self.offer_label = _wrapped(_("Offer text, to copy yourself if you decide to propose the hands:"))
        self.offer_view = _text_view(_("Offer text"))
        self.offer_view.setMaximumHeight(self.offer_view.minimumHeight())
        self.offer_label.setBuddy(self.offer_view)
        self.offer_label.setVisible(False)
        self.offer_view.setVisible(False)
        package_layout.addWidget(self.offer_label)
        package_layout.addWidget(self.offer_view)
        layout.addWidget(self.package_box, 2)

        self.hand_tree.itemExpanded.connect(self._load_hands)
        self.hand_tree.itemChanged.connect(self._refresh)
        return page

    def _build_offer_options(self, package_layout: QVBoxLayout) -> None:
        """The collection code and the opt-in offer text, both chosen from closed lists."""
        code_label = _wrapped(_("Collection code (optional):"))
        self.code_combo = QComboBox()
        self.code_combo.addItem(_("No code"), "")
        code_label.setBuddy(self.code_combo)
        package_layout.addWidget(code_label)
        package_layout.addWidget(self.code_combo, 0, Qt.AlignmentFlag.AlignLeft)

        self.offer_check = QCheckBox(_("Also write an offer text (needs a collection code)"))
        package_layout.addWidget(self.offer_check)
        self.descriptor_grid = QGridLayout()
        self.descriptor_grid.setColumnStretch(1, 1)
        package_layout.addLayout(self.descriptor_grid)
        self.descriptor_labels: list[QLabel] = []
        self.descriptor_combos: dict[str, QComboBox] = {}

        self.code_combo.currentIndexChanged.connect(self._refresh)
        self.offer_check.toggled.connect(self._show_descriptors)

    def _show_descriptors(self, shown: bool) -> None:
        for widget in (*self.descriptor_labels, *self.descriptor_combos.values()):
            widget.setVisible(shown)

    def _fill_offer_options(self) -> None:
        """Read the closed lists once, when there is a first preview."""
        if self.code_combo.count() > 1:
            return
        try:
            codes, choices = self.services.package_choices()
        except Exception as error:  # noqa: BLE001 - a package without a code is still possible
            log.warning("Could not read the package choices: %s", type(error).__name__)
            return
        for code in sorted(codes):
            self.code_combo.addItem(code, code)
        for row, (key, values) in enumerate(choices.items()):
            label = QLabel(_(_DESCRIPTOR_LABELS[key]) if key in _DESCRIPTOR_LABELS else key)
            combo = QComboBox()
            combo.addItem("—", "")
            for value in values:
                text = _(_DESCRIPTOR_VALUE_LABELS[value]) if value in _DESCRIPTOR_VALUE_LABELS else value
                combo.addItem(text, value)
            label.setBuddy(combo)
            self.descriptor_grid.addWidget(label, row, 0)
            self.descriptor_grid.addWidget(combo, row, 1, Qt.AlignmentFlag.AlignLeft)
            label.setVisible(self.offer_check.isChecked())
            combo.setVisible(self.offer_check.isChecked())
            self.descriptor_labels.append(label)
            self.descriptor_combos[key] = combo

    def descriptors(self) -> dict[str, str] | None:
        """What the offer text may say; None when the user did not ask for one."""
        if not self.offer_check.isChecked() or not self.code_combo.currentData():
            return None
        return {key: combo.currentData() for key, combo in self.descriptor_combos.items() if combo.currentData()}

    # ---------------------------------------------------------------- sources

    def add_files(self) -> None:
        if self.busy:
            return
        paths, _filter = QFileDialog.getOpenFileNames(self, _("Add hand history files"))
        self.add_sources(Path(path) for path in paths)

    def add_folder(self) -> None:
        if self.busy:
            return
        path = QFileDialog.getExistingDirectory(self, _("Add a hand history folder"))
        if path:
            self.add_sources([Path(path)])

    def add_sources(self, paths: Iterable[Path]) -> None:
        if self.busy:
            return
        added = [path for path in dict.fromkeys(paths) if path not in self.sources]
        if added:
            self.sources.extend(added)
            self._sources_changed()

    def remove_selected(self) -> None:
        if self.busy:
            return
        rows = {index.row() for index in self.source_list.selectedIndexes()}
        if rows:
            self.sources = [path for row, path in enumerate(self.sources) if row not in rows]
            self._sources_changed()

    def clear_sources(self) -> None:
        if self.busy or not self.sources:
            return
        self.sources = []
        self._sources_changed()

    def _sources_changed(self) -> None:
        self.invalidate()
        self.source_list.clear()
        for path in self.sources:
            self.source_list.addItem(str(path))
        self.items = ()
        self._retry = None
        # A newer selection replaces the scan under way; its result is dropped.
        self._scan = _Task(_scan_sources, self.services, list(self.sources)) if self.sources else None
        self._fill_inventory()
        self.destination_problem_label.setText(self._destination_problem())
        if self._scan is not None:
            self.status_label.setText(_("Looking at the selected files…"))
            self.timer.start()
        else:
            self.status_label.clear()
        self._refresh()

    def _supports(self, item: SourceItem, profile: Profile) -> bool:
        """Whether ``profile`` can process ``item``, by what its room supports."""
        if item.status is not InputStatus.SUPPORTED:
            return False
        return bool(self.capabilities.get(item.room, {}).get(profile.value, {}).get("supported"))

    def _status_text(self, item: SourceItem) -> str:
        status = _(_STATUS_LABELS[item.status])
        if item.status is not InputStatus.SUPPORTED:
            return status
        if self._supports(item, Profile.CONTRIBUTOR):
            return _("{status}: contributor").format(status=status)
        return _("{status}: developer fixture only").format(status=status)

    def _fill_inventory(self) -> None:
        self.inventory_detail.clear()
        self.inventory_table.setRowCount(len(self.items))
        for row, item in enumerate(self.items):
            reason = describe_finding(item.reason)[0] if item.reason else ""
            values = (str(item.ordinal), item.path.name, item.room or "—", self._status_text(item), reason)
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(str(item.path) if column == 1 else value)
                self.inventory_table.setItem(row, column, cell)
        supported = sum(item.status is InputStatus.SUPPORTED for item in self.items)
        if self.items:
            text = _("Files found: {total}. Supported: {supported}. Skipped: {skipped}.").format(
                total=len(self.items),
                supported=supported,
                skipped=len(self.items) - supported,
            )
        elif self._scan is not None:
            text = _("Looking at the selected files…")
        else:
            text = _("Add files or folders to begin.")
        self.inventory_label.setText(text)
        self._fill_profiles()

    def _show_input_detail(self, row: int, *_args: Any) -> None:
        if not 0 <= row < len(self.items):
            self.inventory_detail.clear()
            return
        item = self.items[row]
        reason = describe_finding(item.reason) if item.reason else None
        lines = [str(item.path), self._status_text(item)]
        if reason:
            lines.append(_("{message} What to do: {remedy}").format(message=reason[0], remedy=reason[1]))
        self.inventory_detail.setText("\n".join(lines))

    def _fill_profiles(self) -> None:
        """Offer what the selection allows; never switch the user to a weaker profile."""
        rooms = sorted({item.room for item in self.items if self._supports(item, Profile.DEVELOPER_FIXTURE)})
        current = self.room_combo.currentData()
        self.room_combo.blockSignals(True)
        self.room_combo.clear()
        self.room_combo.addItem(_("Choose a room"), None)
        for room in rooms:
            self.room_combo.addItem(room, room)
        if current in rooms:
            self.room_combo.setCurrentIndex(rooms.index(current) + 1)
        elif len(rooms) == 1:
            self.room_combo.setCurrentIndex(1)
        self.room_combo.blockSignals(False)

        contributor = sum(self._supports(item, Profile.CONTRIBUTOR) for item in self.items)
        others = sum(item.status is InputStatus.SUPPORTED for item in self.items) - contributor
        self.profile_combo.blockSignals(True)
        self.profile_combo.model().item(0).setEnabled(bool(contributor))
        if contributor:
            note = _("Contributor masks names, identifiers, chat and other metadata, and checks each copy.")
            if others:
                note += " " + _("Files of the selection it does not support: {count}.").format(count=others)
            if self.profile is None:
                self.profile_combo.setCurrentIndex(0)
        else:
            note = _("Contributor is not available: none of the selected files is in a format it supports.")
            if self.profile is Profile.CONTRIBUTOR:
                self.profile_combo.setCurrentIndex(-1)
        self.profile_combo.blockSignals(False)
        self.profile_note.setText(note)
        self._update_metadata_text()

    # --------------------------------------------------------------- settings

    @property
    def profile(self) -> Profile | None:
        value = self.profile_combo.currentData()
        return Profile(value) if value else None

    def _update_metadata_text(self) -> None:
        if self.profile is Profile.DEVELOPER_FIXTURE:
            text = _(
                "Developer fixture: identifiers, table names, dates, times, stakes and chat are kept. "
                "Use it only to reproduce a parser problem privately.",
            )
        else:
            text = _(
                "Contributor: hand, tournament and table identifiers are replaced, dates are shifted, chat and "
                "file names are removed. Cards, stacks and actions are kept, as the hands must still replay.",
            )
        self.metadata_label.setText(text)

    def _on_profile_changed(self, *_args: Any) -> None:
        self._update_metadata_text()
        self._on_options_changed()

    def _on_options_changed(self, *_args: Any) -> None:
        """Something the preview was built from has changed."""
        self.invalidate()
        self._refresh()

    def _on_destination_changed(self, *_args: Any) -> None:
        self.approve_check.setChecked(False)
        self.saved_report = None
        self.save_result_label.clear()
        self.report_view.clear()
        self.report_view.setVisible(False)
        self.destination_problem_label.setText(self._destination_problem())
        self._refresh()

    def _destination_problem(self) -> str:
        return destination_problem(self.destination_edit.text(), self.sources)

    def _mapping_problem(self) -> str:
        if not self.mapping_check.isChecked():
            return ""
        text = self.mapping_edit.text().strip()
        if not text:
            return _("Choose where to keep the private mapping file, or untick it.")
        path = Path(text).expanduser()
        if not path.is_absolute():
            return _("Give the full path of the private mapping file.")
        destination = self.destination_edit.text().strip()
        try:
            if destination and _inside(path.resolve(), Path(destination).expanduser().resolve()):
                return _("The private mapping file must not be inside the destination.")
        except (OSError, RuntimeError):
            return _("This destination cannot be read.")
        return ""

    def choose_destination(self) -> None:
        if self.busy:
            return
        parent = QFileDialog.getExistingDirectory(self, _("Choose where to create the destination folder"))
        if parent:
            self.destination_edit.setText(str(fresh_folder(Path(parent))))

    def choose_mapping(self) -> None:
        if self.busy:
            return
        # An existing mapping is reused, not overwritten: no overwrite question.
        path, _filter = QFileDialog.getSaveFileName(
            self,
            _("Private mapping file"),
            "private-mapping.json",
            "JSON (*.json)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if path:
            self.mapping_edit.setText(path)
            self.mapping_check.setChecked(True)

    def options(self) -> BatchOptions:
        profile = self.profile or Profile.CONTRIBUTOR
        mapping = self.mapping_edit.text().strip() if self.mapping_check.isChecked() else ""
        return BatchOptions(
            profile=profile,
            hero=self.hero_edit.text().strip() or None,
            mapping_path=Path(mapping).expanduser() if mapping else None,
            room=self.room_combo.currentData() if profile is Profile.DEVELOPER_FIXTURE else None,
        )

    def _settings_problem(self) -> str:
        """Why a preview cannot start yet, or ""."""
        if not self.items:
            return _("Add files or folders to begin.")
        profile = self.profile
        if profile is None:
            return _("Choose a profile.")
        if profile is Profile.DEVELOPER_FIXTURE and self.room_combo.currentData() is None:
            return _("Choose the room of the developer fixture.")
        if not any(self._supports(item, profile) for item in self.items):
            return _("None of the selected files can be processed with this profile.")
        return self._mapping_problem() or self._destination_problem()

    # ---------------------------------------------------------------- preview

    @property
    def busy(self) -> bool:
        """A preview, a package or a save is running."""
        return self._job is not None or self._save is not None

    def start_preview(self) -> None:
        if self.busy:
            return
        problem = self._settings_problem()
        if problem:
            self.status_label.setText(problem)
            return
        self.invalidate()
        self._retry = self.start_preview
        try:
            job = self.services.start_preview(list(self.sources), self.options())
        except Exception as error:  # noqa: BLE001 - a worker that cannot start is reported by its code
            self._report_failure(error, "worker.start_failed")
            return
        self._start_job(job, "preview", _("Preparing the preview…"))

    def _start_job(self, job: Any, kind: str, message: str) -> None:
        self._job, self._job_kind, self._cancelling = job, kind, False
        self._follow(job)
        self.status_label.setText(message)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self.timer.start()
        self._refresh()

    def _follow(self, job: Any) -> None:
        """Update as soon as the job speaks; the timer remains for the threaded tasks.

        Queued, so a finished job is never released from inside its own signal.
        """
        for name in ("progressed", "finished", "failed"):
            signal = getattr(job, name, None)
            if signal is not None:
                signal.connect(self._tick, Qt.ConnectionType.QueuedConnection)

    def cancel(self) -> None:
        if self._job is None or self._cancelling:
            return
        self._cancelling = True
        self.status_label.setText(_("Cancelling…"))
        self._job.cancel()
        self._refresh()

    def retry(self) -> None:
        if self._retry is not None and not self.busy:
            self._retry()

    def _tick(self) -> None:
        if self._scan is not None and self._scan.done():
            self._finish_scan()
        if self._job is not None:
            self._poll_job()
        if self._save is not None and self._save.done():
            self._finish_save()
        if self._scan is None and not self.busy:
            self.timer.stop()

    def _finish_scan(self) -> None:
        task, self._scan = self._scan, None
        if task is None:
            return
        if task.error is not None:
            self._retry = self._sources_changed
            self._fill_inventory()
            self._report_failure(task.error, "inventory.failed")
            return
        items, self.capabilities = task.value
        self.items = tuple(items)
        self.status_label.clear()
        self._fill_inventory()
        self._refresh()

    def _show_progress(self, events: Sequence[Progress]) -> None:
        if not events:
            return
        event = events[-1]
        stage = _(_STAGE_LABELS[event.stage]) if event.stage in _STAGE_LABELS else _("Working")
        if event.total > 0:
            self.progress_bar.setRange(0, event.total)
            self.progress_bar.setValue(min(event.done, event.total))
        if event.file_ordinal is None:
            text = _("{stage}: {done} of {total}").format(stage=stage, done=event.done, total=event.total)
        else:
            text = _("{stage}, file {file}: {done} of {total}").format(
                stage=stage,
                file=event.file_ordinal,
                done=event.done,
                total=event.total,
            )
        self.status_label.setText(text)

    def _poll_job(self) -> None:
        job, kind = self._job, self._job_kind
        try:
            events = job.poll()
            if not self._cancelling:
                self._show_progress(events)
            if not job.done():
                return
            result: Any = None if self._cancelling else job.result()
        except Exception as error:  # noqa: BLE001 - reported by its code
            cancelled = self._cancelling
            self._end_job(close=True)
            if cancelled:
                self._report_cancelled()
            else:
                self._report_failure(error, "package.failed" if kind == "package" else "worker.failed")
            return
        if result is None or (kind == "preview" and result.report.cancelled):
            self._end_job(close=True)
            self._report_cancelled()
        elif kind == "preview":
            self._end_job(close=False)  # the job owns the staged copies
            self._preview_job = job
            self._show_preview(result)
        else:
            self._end_job(close=True)
            self._show_package(result)

    def _end_job(self, *, close: bool) -> None:
        job, self._job = self._job, None
        self._cancelling = False
        self.progress_bar.setVisible(False)
        if close and job is not None:
            self._close_job(job)

    @staticmethod
    def _close_job(job: Any) -> None:
        try:
            job.close()
        except Exception as error:  # noqa: BLE001 - closing must not keep the window open
            log.warning("Could not close an anonymization job: %s", type(error).__name__)

    def _report_cancelled(self) -> None:
        self.status_label.setText(_("Cancelled. Nothing was exported."))
        self._refresh()

    def _report_failure(self, error: Exception, fallback: str) -> None:
        code, params = _error_code(error, fallback)
        log.warning("Anonymization step failed: %s (%s)", code, type(error).__name__)
        message, remedy = describe_finding(code, params)
        self.status_label.setText(_("{message} What to do: {remedy}").format(message=message, remedy=remedy))
        self.progress_bar.setVisible(False)
        self._refresh()

    # ----------------------------------------------------------------- review

    def invalidate(self) -> None:
        """Forget the preview and its staged copies: they no longer match the settings."""
        if self._preview_job is None and self.preview is None:
            return
        self.preview = None
        self.saved_report = None
        self.package_result = None
        self._retry = None
        self.approve_check.setChecked(False)
        self.reveal_check.setChecked(False)
        for widget in (
            self.review_file_combo,
            self.original_view,
            self.masked_view,
            self.findings_list,
            self.hand_tree,
            self.offer_view,
            self.report_view,
            self.review_summary,
            self.hero_result_label,
            self.categories_label,
            self.risks_label,
            self.export_summary,
            self.save_result_label,
            self.package_result_label,
            self.package_note,
        ):
            widget.clear()
        for widget in (self.report_view, self.offer_label, self.offer_view):
            widget.setVisible(False)
        job, self._preview_job = self._preview_job, None
        if job is not None:
            self._close_job(job)
        self.status_label.setText(_("The preview is out of date: preview the changes again."))

    def _result_label(self, result: FileResult) -> str:
        parts = [
            _("File {file} — {state}, hands: {hands}").format(
                file=result.ordinal,
                state=_(_STATE_LABELS[result.state]),
                hands=result.hands,
            ),
        ]
        if result.kind == "summary":
            parts.append(_("tournament summary"))
        if result.room:
            parts.append(result.room)
        if result.games:
            parts.append(", ".join(_game_name(game) for game in result.games))
        return " · ".join(parts)

    def _show_preview(self, preview: PreviewResult) -> None:
        self.preview = preview
        self._retry = None
        report = preview.report
        counts = {state: sum(result.state is state for result in report.files) for state in FileState}
        summary = _("Validated files: {validated}. Rejected: {rejected}. Skipped: {skipped}.").format(
            validated=counts[FileState.VALIDATED],
            rejected=counts[FileState.REJECTED],
            skipped=counts[FileState.SKIPPED],
        )
        if report.ready:
            verdict = _("The batch passed the checks. Review it, then tick the box below.")
        else:
            verdict = _("The batch cannot be exported: fix the blocking findings, then preview again.")
        self.review_summary.setText(f"{summary}\n{verdict}")
        self.export_summary.setText(summary)

        self.review_file_combo.blockSignals(True)
        self.review_file_combo.clear()
        for result in report.files:
            self.review_file_combo.addItem(self._result_label(result), result.ordinal)
        self.review_file_combo.blockSignals(False)
        self._on_review_file_changed()

        self.findings_list.clear()
        for finding in all_findings(report):
            self.findings_list.addItem(_finding_line(finding))
        if not self.findings_list.count():
            self.findings_list.addItem(_("No findings."))

        masked = ", ".join(f"{_category(name)}: {count}" for name, count in sorted(report.masked.items()))
        self.categories_label.setText(
            _("Masked: {masked}\nKept on purpose: {retained}").format(
                masked=masked or "—",
                retained=", ".join(_category(name) for name in report.retained) or "—",
            ),
        )
        self.risks_label.setText(self._risk_text(preview.options.profile))
        contributor = preview.options.profile is Profile.CONTRIBUTOR
        self.package_note.setText(
            "" if contributor else _("A community package is made from the contributor profile only."),
        )
        self.package_box.setVisible(contributor)
        if contributor:
            self._fill_offer_options()
        self._fill_hand_tree(report)
        self.status_label.clear()
        self._refresh()
        self.tabs.setCurrentIndex(STEP_REVIEW)

    @staticmethod
    def _risk_text(profile: Profile) -> str:
        if profile is Profile.DEVELOPER_FIXTURE:
            return _(
                "Residual risk: with identifiers and dates kept, anyone who can look the games up can name "
                "the players. Do not publish these copies.",
            )
        return _(
            "Residual risk: someone who played at the table, or the room itself, may recognise the hands from "
            "their cards, amounts and order. A successful export grants no right to publish them.",
        )

    def _hero_text(self, *, with_name: bool) -> str:
        """What became of the Hero; the real name only during the local comparison."""
        real = self.preview.hero if self.preview is not None else None
        if real is None:
            return _("No Hero was identified in this batch.")
        if with_name:
            return _("Your Hero, {name}, appears as “Hero” in the copies.").format(name=real)
        return _("Your Hero appears as “Hero” in the copies.")

    def _current_result(self) -> FileResult | None:
        ordinal = self.review_file_combo.currentData()
        if self.preview is None or ordinal is None:
            return None
        return next((result for result in self.preview.report.files if result.ordinal == ordinal), None)

    def _on_review_file_changed(self, *_args: Any) -> None:
        self.reveal_check.setChecked(False)
        result = self._current_result()
        self.reveal_check.setEnabled(result is not None)
        if result is None:
            self.masked_view.clear()
            self.hero_result_label.clear()
            return
        self.hero_result_label.setText(self._hero_text(with_name=False))
        name = result.output_name
        text = ""
        if self.preview is not None and self.preview.staging_dir is not None and name and Path(name).name == name:
            try:
                text = read_preview_text(self.preview.staging_dir / "out" / name)
            except OSError:
                text = _("This copy cannot be read.")
        self.masked_view.setPlainText(text or _("No copy was produced for this file."))

    def _show_original(self, shown: bool) -> None:
        self.original_pane.setVisible(shown)
        self.original_view.clear()
        if self.preview is None:
            return
        self.hero_result_label.setText(self._hero_text(with_name=shown))
        if not shown:
            return
        self._balance_comparison()
        ordinal = self.review_file_combo.currentData()
        item = next((item for item in self.preview.items if item.ordinal == ordinal), None)
        text = _("This file cannot be read.")
        if item is not None:
            with contextlib.suppress(OSError):
                text = read_preview_text(item.path)
        self.original_view.setPlainText(text)

    def _balance_comparison(self, *_args: Any) -> None:
        """Give each side half: a pane that was hidden would come back as a sliver."""
        if self.reveal_check.isChecked():
            self.compare_splitter.setSizes([10_000, 10_000])

    def hide_original(self) -> None:
        self.reveal_check.setChecked(False)

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API, pylint: disable=invalid-name
        self.hide_original()
        super().hideEvent(event)

    # ----------------------------------------------------------------- export

    @property
    def approved(self) -> bool:
        return self.preview is not None and self.preview.report.ready and self.approve_check.isChecked()

    def save_copies(self) -> None:
        if self.busy or not self.approved or self.saved_report is not None:
            return
        problem = self._destination_problem() or self._mapping_problem()
        if problem:
            self.status_label.setText(problem)
            return
        destination = Path(self.destination_edit.text().strip()).expanduser()
        self._retry = self.save_copies
        # Not a daemon thread: quitting waits for the publication to finish.
        self._save = _Task(self._preview_job.save, destination, daemon=False)
        self.status_label.setText(_("Saving the copies…"))
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self.timer.start()
        self._refresh()

    def _finish_save(self) -> None:
        task, self._save = self._save, None
        if task is None:
            return
        self.progress_bar.setVisible(False)
        if task.error is not None:
            self._report_failure(task.error, "save.failed")
        else:
            self._show_saved(task.value)
        if self._close_requested:
            self.close()

    def _show_saved(self, report: BatchReport) -> None:
        self.saved_report = report
        self._retry = None
        lines = [
            _("Saved files: {count}\nDestination: {destination}").format(
                count=sum(result.state is FileState.VALIDATED for result in report.files),
                destination=self.destination_edit.text().strip(),
            ),
        ]
        lines.extend(_finding_line(finding) for finding in all_findings(report))
        self.save_result_label.setText("\n".join(lines))
        try:
            text = self.services.privacy_report(report)
        except Exception as error:  # noqa: BLE001 - the copies are saved; only the report is missing
            log.warning("Could not build the privacy report: %s", type(error).__name__)
            text = _("The privacy report could not be produced.")
        self.report_view.setPlainText(text)
        self.report_view.setVisible(True)
        self.status_label.setText(_("The anonymized copies are saved on this computer."))
        self._refresh()

    # ---------------------------------------------------------------- package

    def _fill_hand_tree(self, report: BatchReport) -> None:
        self.hand_tree.blockSignals(True)
        self.hand_tree.clear()
        for result in report.files:
            if result.state is not FileState.VALIDATED:
                continue
            node = QTreeWidgetItem([self._result_label(result)])
            node.setData(0, Qt.ItemDataRole.UserRole, result.ordinal)
            node.setFlags(node.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            node.setCheckState(0, Qt.CheckState.Unchecked)
            # The hands are read only when the file is opened.
            node.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            self.hand_tree.addTopLevelItem(node)
        self.hand_tree.blockSignals(False)

    def _load_hands(self, node: QTreeWidgetItem) -> None:
        if node.parent() is not None or node.childCount() or self.preview is None:
            return
        ordinal = node.data(0, Qt.ItemDataRole.UserRole)
        hands: Sequence[Any] = [hand for hand in self.preview.hands if hand.file_ordinal == ordinal]
        if not hands:
            try:
                hands = self.services.list_hands(self.preview, ordinal)
            except Exception as error:  # noqa: BLE001 - the whole file can still be chosen
                self._report_failure(error, "package.list_failed")
                return
        state = node.checkState(0)
        self.hand_tree.blockSignals(True)
        for hand in hands:
            child = QTreeWidgetItem(
                [_("Hand {hand} — {game}").format(hand=hand.hand_ordinal, game=_game_name(hand.game))]
            )
            child.setData(0, Qt.ItemDataRole.UserRole, hand.hand_ordinal)
            child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            child.setCheckState(0, state)
            node.addChild(child)
        if node.childCount():
            node.setFlags(node.flags() | Qt.ItemFlag.ItemIsAutoTristate)
        self.hand_tree.blockSignals(False)

    def selections(self) -> list[Selection]:
        """The chosen files and hands, by local ordinal."""
        code = self.code_combo.currentData()
        chosen: list[Selection] = []
        for row in range(self.hand_tree.topLevelItemCount()):
            node = self.hand_tree.topLevelItem(row)
            state = node.checkState(0)
            if state == Qt.CheckState.Unchecked:
                continue
            hands = None
            if state == Qt.CheckState.PartiallyChecked:
                hands = tuple(
                    node.child(index).data(0, Qt.ItemDataRole.UserRole)
                    for index in range(node.childCount())
                    if node.child(index).checkState(0) == Qt.CheckState.Checked
                )
            chosen.append(Selection(node.data(0, Qt.ItemDataRole.UserRole), hands, code))
        return chosen

    def create_package(self) -> None:
        if self.busy or not self.approved or not self.selections():
            return
        # A package is never written over a file: no overwrite question to ask.
        path, _filter = QFileDialog.getSaveFileName(
            self,
            _("Save the private package"),
            "private-contribution.zip",
            "ZIP (*.zip)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not path:
            return
        destination = Path(path)
        if destination.suffix.lower() != ".zip":
            destination = destination.with_name(destination.name + ".zip")
        if destination.exists() or destination.is_symlink():
            self.status_label.setText(_("This file already exists. Give the package a new name."))
            return
        self._package_to(destination)

    def _package_to(self, destination: Path) -> None:
        selections = self.selections()
        if self.busy or not self.approved or not selections or self.preview is None:
            return
        self.package_result = None
        self.package_result_label.clear()
        self.offer_view.clear()
        self.offer_view.setVisible(False)
        self.offer_label.setVisible(False)
        self._retry = lambda: self._package_to(destination)
        try:
            job = self.services.start_package(self.preview, selections, destination, descriptors=self.descriptors())
        except Exception as error:  # noqa: BLE001 - reported by its code
            self._report_failure(error, "package.start_failed")
            return
        self._start_job(job, "package", _("Making the package…"))

    def _show_package(self, result: PackageResult) -> None:
        self.package_result = result
        lines = [_finding_line(finding) for finding in result.findings]
        if any(finding.severity is Severity.BLOCKER for finding in result.findings):
            lines.insert(0, _("The package was refused."))
        else:
            self._retry = None
            lines.insert(
                0,
                _("Package for private handoff: {path}\nIt holds: {entries}").format(
                    path=result.path,
                    entries=", ".join(result.entries),
                ),
            )
            self.offer_view.setPlainText(result.offer_text)
            self.offer_view.setVisible(bool(result.offer_text))
            self.offer_label.setVisible(bool(result.offer_text))
        self.package_result_label.setText("\n".join(lines))
        self.status_label.clear()
        self._refresh()

    # ------------------------------------------------------------- navigation

    def _on_step_changed(self, index: int) -> None:
        if index != STEP_REVIEW:
            self.hide_original()
        self._refresh()

    def _go_back(self) -> None:
        self.tabs.setCurrentIndex(max(STEP_SOURCES, self.tabs.currentIndex() - 1))

    def _go_next(self) -> None:
        self.tabs.setCurrentIndex(min(STEP_EXPORT, self.tabs.currentIndex() + 1))

    def _refresh(self, *_args: Any) -> None:
        """Enable exactly what the current state allows."""
        if not self._ready_to_refresh:
            return  # signals emitted while the window is being built
        busy = self.busy
        step = self.tabs.currentIndex()
        for widget in (
            self.add_files_button,
            self.add_folder_button,
            self.source_list,
            self.hero_edit,
            self.mapping_check,
            self.mapping_edit,
            self.mapping_button,
            self.destination_edit,
            self.destination_button,
            self.profile_combo,
            self.review_file_combo,
            self.hand_tree,
            self.code_combo,
            self.offer_check,
            *self.descriptor_combos.values(),
        ):
            widget.setEnabled(not busy)
        self.room_combo.setEnabled(not busy and self.profile is Profile.DEVELOPER_FIXTURE)
        self.remove_button.setEnabled(not busy and bool(self.source_list.selectedIndexes()))
        self.clear_button.setEnabled(not busy and bool(self.sources))

        self.tabs.setTabEnabled(STEP_SETTINGS, bool(self.items))
        self.tabs.setTabEnabled(STEP_REVIEW, self.preview is not None)
        self.tabs.setTabEnabled(STEP_EXPORT, self.approved)

        ready = self.preview is not None and self.preview.report.ready
        self.approve_check.setEnabled(ready and not busy)
        self.save_button.setEnabled(self.approved and not busy and self.saved_report is None)
        self.package_box.setEnabled(self.approved)
        self.package_button.setEnabled(self.approved and not busy and bool(self.selections()))

        self.cancel_button.setVisible(self._job is not None)
        self.cancel_button.setEnabled(not self._cancelling)
        self.retry_button.setVisible(self._retry is not None and not busy and self._scan is None)
        self.back_button.setEnabled(step > STEP_SOURCES)
        previewing = step == STEP_SETTINGS and self.preview is None
        problem = self._settings_problem() if previewing else ""
        self.preview_button.setVisible(previewing)
        self.preview_button.setEnabled(not busy and not problem)
        self.preview_button.setToolTip(problem)
        # The disabled button says why in the page too: a tooltip is out of a keyboard's reach.
        self.settings_problem_label.setText(problem)
        self.next_button.setVisible(step < STEP_EXPORT and not previewing)
        if step == STEP_SOURCES:
            self.next_button.setEnabled(bool(self.items) and not busy)
        elif step == STEP_SETTINGS:
            self.next_button.setEnabled(not busy)
        else:
            self.next_button.setEnabled(self.approved)

    # ---------------------------------------------------------------- closing

    def done(self, result: int) -> None:
        """Every way of closing ends here: Close, Escape and the window button."""
        if self._save is not None and not self._save.done():
            # The copies are being published: close as soon as that is over.
            self._close_requested = True
            self.status_label.setText(_("The window closes when the copies are saved."))
            return
        self.shutdown()
        super().done(result)

    def shutdown(self) -> None:
        """Cancel what runs and remove the staged copies."""
        self.timer.stop()
        self.hide_original()
        self._scan = None
        if self._save is not None:
            self._save.join()
            self._save = None
        if self._job is not None:
            with contextlib.suppress(Exception):
                self._job.cancel()
            self._end_job(close=True)
        self.invalidate()


def show_hand_history_anonymizer(parent: QWidget | None = None) -> HandHistoryAnonymizerDialog:
    """Open the anonymizer, modeless."""
    from fpdb_3_legacy.hh_batch.staging import sweep_stale

    # Copies left by a killed run are removed now, not when the next job starts.
    try:
        sweep_stale()
    except OSError as error:
        log.warning("Could not remove stale anonymization files: %s", type(error).__name__)
    dialog = HandHistoryAnonymizerDialog(parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    dialog.show()
    return dialog
