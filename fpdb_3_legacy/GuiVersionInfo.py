"""The Help ▸ Version tab: what build is running, and on top of what.

Issue #226: the only place fpdb reported its own identity was a modal About box
with a licence notice, so "which version are you on?" turned into a support
round trip on every bug report. This tab answers it in one screen -- version,
packaging, checkout, interpreter and libraries, config path, database -- and
adds a *Copy report* button, because the value of these facts is that they end
up pasted into an issue.

All the collection lives in :mod:`fpdb_3_legacy.version_info`; this module only
lays it out, which keeps the facts testable without a Qt event loop.
"""

from __future__ import annotations

import queue
import threading
import time

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import version_info
from fpdb_3_legacy.i18n import gettext as _


def _escape(value: object) -> str:
    """Escape a collected value for the HTML report.

    Paths and platform strings are arbitrary user data -- a Windows config path
    or an OS release string can carry ``&`` or ``<`` -- and unescaped they would
    silently swallow part of the line the reader needs.
    """
    text = str(value)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _git_lines(git: version_info.GitCheckout) -> list[tuple[str, str]]:
    """Rows describing the checkout, or a single row saying there is none."""
    if git.is_repository is None:
        return [(_("Git checkout"), _("unknown"))]
    if not git.is_repository:
        return [(_("Git checkout"), _("not a git checkout (packaged or exported build)"))]
    state = _("unknown") if git.dirty is None else (_("modified (uncommitted changes)") if git.dirty else _("clean"))
    return [
        (_("Git commit"), git.commit),
        (_("Git branch"), git.branch),
        (_("Working tree"), state),
    ]


def _provenance_lines(provenance: dict[str, str]) -> list[tuple[str, str]]:
    """The facts the packaging embedded about itself, when it embedded any (#1146).

    A packaged build has no repository to read, so without these rows the tab
    could only say that it is not a checkout -- which is exactly the question a
    bug report is answered with elsewhere: the window title names the build, and
    the tab has to agree with it.
    """
    if not provenance:
        return []
    rows: list[tuple[str, str]] = []
    if provenance.get("describe"):
        rows.append((_("Built from"), provenance["describe"]))
    if provenance.get("packaging"):
        rows.append((_("Built by"), provenance["packaging"]))
    if provenance.get("built_at"):
        rows.append((_("Built at"), provenance["built_at"]))
    return rows


def report_rows(report: version_info.VersionReport) -> list[tuple[str, str]]:
    """Flatten the report into the ordered label/value rows the tab shows.

    Ordering is deliberate: the two facts a maintainer asks for first (version,
    packaging) lead, the checkout details follow, then the environment, and the
    session-specific paths close it out. The same rows feed the rendered table
    and the clipboard text, so the two can never disagree.
    """
    rows: list[tuple[str, str]] = [
        (_("FPDB version"), report.version),
        (_("Packaging"), report.packaging),
    ]
    rows.extend(_provenance_lines(report.provenance))
    rows.extend(_git_lines(report.git))
    rows.extend(report.runtime.items())
    rows.append((_("Configuration file"), report.config_file))
    rows.append((_("Database"), report.database))
    return rows


def report_as_text(report: version_info.VersionReport) -> str:
    """The report as plain text, ready to paste into a GitHub issue.

    Markdown fences wrap it so it survives the issue form's formatting instead
    of collapsing into one paragraph.
    """
    rows = report_rows(report)
    width = max(len(label) for label, _value in rows)
    body = "\n".join(f"{label.ljust(width)} : {value}" for label, value in rows)
    return f"```\nFPDB environment report\n{body}\n```"


# Workers never hold a widget, configuration object, or database connection.
# A daemon lets application shutdown proceed even if an optional import stalls.
_PROBE_TIMEOUT_SECONDS = 20.0


def _collect_in_background(version, config_file, database, results, cancelled):
    try:
        report = version_info.collect_report_from_snapshot(version, config_file, database)
    except Exception:  # noqa: BLE001 - display a partial report on probe failure
        report = None
    if not cancelled.is_set():
        results.put(report)


class GuiVersionInfo(QWidget):
    """Read-only view of the running build's version and environment."""

    def __init__(self, config=None, db=None, version: str = version_info.UNKNOWN, parent=None) -> None:
        super().__init__(parent)
        self.version = version
        self._config_file = getattr(config, "file", None)
        self._database = version_info.database_status(db)
        self.report = version_info.VersionReport(
            version=version, packaging=version_info.detect_packaging(),
            git=version_info.GitCheckout(None, dirty=None),
            config_file=self._config_file or version_info.UNKNOWN, database=self._database,
        )
        self._loading = True
        self._cancelled: threading.Event | None = None
        self._results: queue.SimpleQueue[version_info.VersionReport | None] | None = None
        self._deadline = 0.0
        self._poll = QTimer(self)
        self._poll.setInterval(50)
        self._poll.timeout.connect(self._receive_report)
        self._start_timer = QTimer(self)
        self._start_timer.setSingleShot(True)
        self._start_timer.timeout.connect(self._start_probe)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        title = QLabel(f"FPDB {self.report.version}")
        title.setObjectName("versionInfoTitle")
        title.setStyleSheet("font-size: 22px; font-weight: bold;")
        layout.addWidget(title)

        self.browser = QTextBrowser()
        self.browser.setObjectName("versionInfoBrowser")
        # The links are the whole point of the "Links" section, and a QTextBrowser
        # would otherwise try to navigate to them inside itself and blank the view.
        self.browser.setOpenExternalLinks(True)
        self.browser.setHtml(self._build_html())

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.browser)
        layout.addWidget(scroll, stretch=1)

        buttons = QHBoxLayout()
        self.copy_button = QPushButton(_("Copy report"))
        self.copy_button.setToolTip(_("Copy these details to the clipboard for a bug report"))
        self.copy_button.clicked.connect(self.copy_report)
        buttons.addWidget(self.copy_button)
        buttons.addStretch(1)
        self.status_label = QLabel("")
        buttons.addWidget(self.status_label)
        layout.addLayout(buttons)
        self.copy_button.setEnabled(False)
        self.status_label.setText(_("Loading…"))

    def paintEvent(self, event):  # noqa: N802 - Qt API  # pylint: disable=invalid-name
        super().paintEvent(event)
        if self._loading and self._cancelled is None and not self._start_timer.isActive():
            self._start_timer.start(0)

    def _start_probe(self):
        if self.isVisible() and self._loading and self._cancelled is None:
            self._cancelled = threading.Event()
            self._results = queue.SimpleQueue()
            self._deadline = time.monotonic() + _PROBE_TIMEOUT_SECONDS
            threading.Thread(
                target=_collect_in_background,
                args=(self.version, self._config_file, self._database, self._results, self._cancelled),
                daemon=True,
            ).start()
            self._poll.start()

    def closeEvent(self, event):  # noqa: N802 - Qt API  # pylint: disable=invalid-name
        self._cancel_probe()
        super().closeEvent(event)

    def _cancel_probe(self):
        self._start_timer.stop()
        if self._cancelled is not None:
            self._cancelled.set()
        self._cancelled = None
        self._results = None
        self._poll.stop()

    def _receive_report(self):
        if self._results is None:
            return
        try:
            report = self._results.get_nowait()
        except queue.Empty:
            if time.monotonic() < self._deadline:
                return
            report = None
        self._cancel_probe()
        self._loading = False
        if report is None:
            self.status_label.setText(_("Unavailable"))
        else:
            self.report = report
            self.status_label.setText("")
        self.browser.setHtml(self._build_html())
        self.copy_button.setEnabled(True)

    def _build_html(self) -> str:
        rows = "".join(
            "<tr>"
            f'<td style="padding: 4px 18px 4px 0; white-space: nowrap; font-weight: bold;">{_escape(label)}</td>'
            f'<td style="padding: 4px 0;">{_escape(value)}</td>'
            "</tr>"
            for label, value in (
                [(_("FPDB version"), self.report.version), (_("Packaging"), self.report.packaging)]
                if self._loading else report_rows(self.report)
            )
        )
        links = "".join(
            f'<li><a href="{url}">{_escape(label)}</a></li>'
            for label, url in (
                (_("GitHub repository"), version_info.REPOSITORY_URL),
                (_("Documentation"), version_info.DOCUMENTATION_URL),
                (_("Report an issue"), version_info.ISSUES_URL),
            )
        )
        # Outside the f-strings: xgettext before 0.22 does not see a call in one (#444).
        version_heading = _escape(_("Version and environment"))
        links_heading = _escape(_("Links"))
        return (
            "<div>"
            f"<h3>{version_heading}</h3>"
            f'<table style="border-collapse: collapse;">{rows}</table>'
            f"<h3>{links_heading}</h3>"
            f"<ul>{links}</ul>"
            "</div>"
        )

    def copy_report(self) -> None:
        """Put the plain-text report on the clipboard and confirm it happened.

        Without the confirmation the button looks inert -- nothing on screen
        changes -- and users click it repeatedly wondering whether it worked.
        """
        if self._loading:
            return
        clipboard = QGuiApplication.clipboard()
        if clipboard is None:  # no display / offscreen platform plugin
            self.status_label.setText(_("Clipboard unavailable"))
            return
        clipboard.setText(report_as_text(self.report))
        self.status_label.setText(_("Report copied to clipboard"))
