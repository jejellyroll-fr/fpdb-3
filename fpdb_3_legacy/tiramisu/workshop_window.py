"""The skin workshop's window: choose a folder, see what to fix, see it drawn (#1362, #1363)."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QFontDatabase, QImage, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.tiramisu import launch, profiles, workshop
from fpdb_3_legacy.tiramisu.installs import Installation
from fpdb_3_legacy.tiramisu.settings import Settings

BUILTIN = "The built-in table"
_POLL_MILLISECONDS = 1000


# This dialog owns the controls for its single form; grouping them behind
# artificial proxy objects would make signal wiring harder to follow.
class WorkshopDialog(QDialog):  # pylint: disable=too-many-instance-attributes
    """A skin folder, checked and drawn by the chosen copy's own tool."""

    def __init__(
        self,
        settings: Settings,
        starter: launch.Starter,
        remember: Callable[..., None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Table skin workshop")
        self._settings, self._starter, self._remember = settings, starter, remember
        self._copies: list[Installation] = []
        self._other: Path | None = None
        self._drawn = QPixmap()
        self._output_image = workshop.output_image(uuid4().hex)
        self._then: Callable[[int, str], None] | None = None
        #: The profile a running tool holds, and what frees it.
        self._held: tuple[profiles.Profile, str] | None = None

        # One tool at a time, off the window's thread: a drawing takes seconds, the hands a minute.
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.started.connect(self._tool_holds)
        self.process.finished.connect(lambda code, _status: self._ended(code))
        self.process.errorOccurred.connect(self._not_started)

        self.copy_box = QComboBox()
        self.folder_label = self._line()
        self.folder_button = QPushButton("Choose the skin's folder…")
        self.against_box = QComboBox()
        self.against_box.addItems([BUILTIN, "Another skin folder…"])
        self.scenario_box = QComboBox()
        self.theme_box = QComboBox()
        self.theme_box.addItems(list(workshop.THEMES))
        self.dense_box = QCheckBox("High-density screen")
        self.draw_button = QPushButton("Check and draw")
        self.save_button = QPushButton("Save the comparison…")
        self.message = self._line()
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.full_size = QCheckBox("Full size")
        self.skin_button = QPushButton("Open fpdb with this skin")
        self.builtin_button = QPushButton("Open fpdb with the built-in table")
        self.hands_button = QPushButton("Add invented hands (about a minute)")
        self._lay_out()
        self._connect()
        self._poll = QTimer(self)
        self._poll.setInterval(_POLL_MILLISECONDS)
        self._poll.timeout.connect(self.refresh)
        self._poll.start()

    @staticmethod
    def _line() -> QLabel:
        label = QLabel()
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def _lay_out(self) -> None:
        choices = QGridLayout()
        choices.setColumnStretch(1, 1)
        rows: list[tuple[str, QWidget]] = [
            ("Copy of fpdb", self.copy_box),
            ("Skin", self.folder_label),
            ("Compared with", self.against_box),
            ("Invented hand", self.scenario_box),
            ("Window colours", self.theme_box),
        ]
        for row, (title, widget) in enumerate(rows):
            label = QLabel(title)
            label.setBuddy(widget)
            choices.addWidget(label, row, 0)
            choices.addWidget(widget, row, 1)
        choices.addWidget(self.folder_button, 1, 2)
        choices.addWidget(self.dense_box, 4, 2)
        draw = self._row(self.draw_button, self.save_button, self.full_size)
        self.picture = QScrollArea()
        self.picture.setWidget(self.image)
        self.picture.setWidgetResizable(True)
        # Always there, so that the width a picture is fitted to does not change once it is shown.
        self.picture.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        layout = QVBoxLayout(self)
        layout.addLayout(choices)
        layout.addLayout(draw)
        layout.addWidget(self.message)
        layout.addWidget(self.picture, 5)
        layout.addWidget(self.report, 2)
        layout.addLayout(self._row(self.skin_button, self.builtin_button, self.hands_button))
        self.resize(1000, 760)

    @staticmethod
    def _row(*widgets: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        for widget in widgets:
            row.addWidget(widget)
        row.addStretch(1)
        return row

    def _connect(self) -> None:
        self.copy_box.currentIndexChanged.connect(self._copy_changed)
        self.folder_button.clicked.connect(self._choose_skin)
        self.against_box.activated.connect(self._choose_other)
        self.draw_button.clicked.connect(self.draw)
        self.save_button.clicked.connect(self._save)
        self.full_size.toggled.connect(self._show_picture)
        self.skin_button.clicked.connect(lambda: self._open(self.skin()))
        self.builtin_button.clicked.connect(lambda: self._open(None))
        self.hands_button.clicked.connect(self.add_hands)

    # -- choices ---------------------------------------------------------------------------------------------------

    def offer(self, copies: list[Installation | None]) -> None:
        """The copies the launcher knows, the first that can check a skin chosen."""
        self._copies = [found for found in copies if found is not None and found.launchable]
        self.copy_box.blockSignals(True)
        self.copy_box.clear()
        self.copy_box.addItems([found.label for found in self._copies])
        able = next((index for index, found in enumerate(self._copies) if not workshop.why_not_check(found)), 0)
        self.copy_box.setCurrentIndex(able)
        self.copy_box.blockSignals(False)
        self._copy_changed()

    def copy(self) -> Installation | None:
        index = self.copy_box.currentIndex()
        return self._copies[index] if 0 <= index < len(self._copies) else None

    def skin(self) -> Path:
        return Path(self._settings.skin)

    def _copy_changed(self) -> None:
        found = self.copy()
        self.scenario_box.clear()
        self.scenario_box.addItems(workshop.scenarios(found) if found is not None else [])
        self.message.setText(workshop.why_not_check(found))
        self.refresh()

    def _choose_skin(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "The folder that holds the SVG files", self._settings.skin)
        if folder:
            self._remember(skin=folder)
            self.message.setText(workshop.why_not_check(self.copy()))
            self.refresh()

    def _choose_other(self, index: int) -> None:
        self._other = None
        if index:
            folder = QFileDialog.getExistingDirectory(self, "The other skin's folder", self._settings.skin)
            self._other = Path(folder) if folder else None
        self.against_box.setCurrentIndex(1 if self._other else 0)
        self.against_box.setItemText(1, f"Skin “{self._other.name}”" if self._other else "Another skin folder…")

    def refresh(self) -> None:
        """What can be done now."""
        found, busy = self.copy(), self._then is not None
        chosen = bool(self._settings.skin) and self.skin().is_dir()
        gone = bool(self._settings.skin) and not chosen
        name = f"“{self.skin().name}” is not there any more. Choose it again." if gone else self.skin().name
        self.folder_label.setText(name if self._settings.skin else "None chosen")
        self.draw_button.setEnabled(chosen and not busy and not workshop.why_not_check(found))
        self.save_button.setEnabled(not self._drawn.isNull() and not busy)
        idle = found is not None and not busy and not self._starter.running(workshop.WORKSHOP)
        self.skin_button.setEnabled(idle and chosen)
        self.builtin_button.setEnabled(idle)
        self.hands_button.setEnabled(idle and found is not None and found.launchable)
        for widget in (self.copy_box, self.folder_button, self.against_box):
            widget.setEnabled(not busy)

    # -- the tools -------------------------------------------------------------------------------------------------

    def _hold(self, own: profiles.Profile, *, alone: bool) -> None:
        """Take the profile, so that nothing empties it or opens it under a tool.

        A drawing leaves the profile's hands alone, and can share it with the fpdb that is
        open on it: that one already keeps it from being emptied.
        """
        try:
            self._held = own, own.lock()
        except profiles.ProfileError as exc:
            if alone or own.holder() is None:
                raise launch.LaunchRefusedError([str(exc)]) from exc

    def _tool_holds(self) -> None:
        if self._held is not None:
            own, claim = self._held
            with contextlib.suppress(OSError):  # the tool runs; the profile stays this process's
                own.hand_over(self.process.processId(), claim)

    def _free(self) -> None:
        if self._held is not None:
            own, claim = self._held
            self._held = None
            own.unlock(claim)

    def _start(
        self, found: Installation, command: tuple[str, ...], then: Callable[[int, str], None], *, alone: bool = False
    ) -> None:
        own = workshop.prepare()
        environment = QProcessEnvironment()
        for name, value in launch.child_environment(found, own).items():
            environment.insert(name, value)
        environment.insert("PYTHONIOENCODING", "utf-8")
        if command[2].endswith(workshop.CHECK_MODULE):
            environment.insert("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", "offscreen"))
        self._hold(own, alone=alone)
        self._then = then
        self.process.setProcessEnvironment(environment)
        self.process.setWorkingDirectory(str(found.root))
        self.process.start(command[0], list(command[1:]))
        self.refresh()

    def _ended(self, code: int) -> None:
        self._free()
        then, self._then = self._then, None
        printed = bytes(self.process.readAll().data()).decode("utf-8", "replace")
        if then is not None:
            then(code, printed)
        self.refresh()

    def _not_started(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._free()
            self._then = None
            self.message.setText("The copy's Python could not be started.")
            self.refresh()

    def draw(self) -> None:
        """Check the folder and draw it, from its files as they are now."""
        found = self.copy()
        if found is None or workshop.why_not_check(found) or self._then is not None:
            return
        output = self._output_image
        wanted = workshop.Render(
            skin=self.skin(),
            against=self._other,
            scenario=self.scenario_box.currentText(),
            theme=workshop.THEMES[self.theme_box.currentText()],
            dpr=2 if self.dense_box.isChecked() else 1,
        )
        self._drawn = QPixmap()
        self._show_picture()
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            for old in (output, output.with_suffix(".json")):
                old.unlink(missing_ok=True)  # a failed drawing must not show the one before
            self.message.setText("Drawing…")
            self._start(found, workshop.check_command(found, wanted, output), lambda *end: self._show(found, *end))
        except (launch.LaunchRefusedError, OSError) as exc:
            self.message.setText(str(exc))

    def _show(self, found: Installation, code: int, printed: str) -> None:
        output = self._output_image
        # Where the drawing lies until it is saved is the launcher's business.
        own = ("Preview:", "Record:")
        self.report.setPlainText("\n".join(line for line in printed.splitlines() if not line.startswith(own)))
        # Read through QImage, which keeps no cache: a path that was drawn before is read again.
        self._drawn = QPixmap.fromImage(QImage(str(output)))
        self._show_picture()
        if self._drawn.isNull():
            self.message.setText("The skin could not be drawn. What the tool said is below.")
            return
        workshop.stamp(output, found)
        self.message.setText(
            "Something in the skin must be fixed: see below." if code else "Drawn from the files as they are now."
        )

    def _show_picture(self) -> None:
        if self._drawn.isNull():
            self.image.setPixmap(QPixmap())
            return
        width = self.picture.viewport().width()
        fitted = self.full_size.isChecked() or self._drawn.width() <= width
        smooth = Qt.TransformationMode.SmoothTransformation
        self.image.setPixmap(self._drawn if fitted else self._drawn.scaledToWidth(width, smooth))

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        super().resizeEvent(event)
        self._show_picture()

    def _save(self) -> None:
        name, _filter = QFileDialog.getSaveFileName(self, "Save the comparison", "skin-comparison.png", "PNG (*.png)")
        if not name:
            return
        try:
            image, record = workshop.keep(self._output_image, Path(name))
            self.message.setText(f"Saved {image.name}, and how it was made in {record.name}.")
        except OSError as exc:
            self.message.setText(f"It could not be saved: {exc.strerror}.")

    # -- fpdb itself -----------------------------------------------------------------------------------------------

    def _open(self, skin: Path | None) -> None:
        found = self.copy()
        if found is None:
            return
        try:
            made = workshop.plan(found, skin)
            self._starter.start(made)
        except launch.LaunchRefusedError as exc:
            self.message.setText("\n".join(exc.reasons))
        else:
            empty = made.profile is not None and not workshop.has_hands(made.profile)
            hint = " It has no hands yet: close it and add invented ones to have something to replay." if empty else ""
            self.message.setText(
                f"fpdb is opening in the workshop's test profile. After a change, reopen its replayer.{hint}"
            )
        self.refresh()

    def add_hands(self) -> None:
        """Invented hands for the workshop's profile, made by the copy's own generator."""
        found = self.copy()
        if found is None or self._then is not None:
            return
        try:
            command = workshop.demo_command(found, workshop.prepare())
            if command is None:
                self.message.setText("Only a source copy can invent hands.")
                return
            self.message.setText("Inventing hands and importing them: about a minute…")
            self._start(found, command, self._hands_added, alone=True)
        except launch.LaunchRefusedError as exc:
            self.message.setText(str(exc))

    def _hands_added(self, code: int, printed: str) -> None:
        self.report.setPlainText(printed)
        done = "The workshop's fpdb has invented hands to replay."
        self.message.setText("The hands could not be made. What the tool said is below." if code else done)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        """Stop a tool that is still running: it only writes to the launcher's folder."""
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self._then = None
            self.process.kill()
            self.process.waitForFinished(5000)
        super().closeEvent(event)
