"""Read a user guide in a window beside the screen it explains (#1127).

``help_links`` says *which* guide belongs to a screen; this module is the thing
that shows it. The two are kept apart on purpose: the table stays importable
without Qt (a parser, a tool or a test reads it), and the window is only built
when somebody presses Help.

What a reader gets:

* the guide rendered as GitHub-flavoured Markdown -- headings, tables, lists,
  fenced code, inline images and Unicode -- by :class:`QTextBrowser`. No browser
  engine, no Node, no JavaScript and no network: a guide is one local file and
  the images beside it;
* images served through :meth:`GuideBrowser.loadResource`, which reads a file
  only when it sits inside the docs directory and carries an image suffix. Qt's
  own default implementation happily loads *any* local path a document names, so
  a guide that says ``![](../../../etc/passwd)`` would otherwise be a file read
  the documentation never intended; here it is a warning and a gap in the page;
* one window reused for every topic. It is not modal: a reader keeps working in
  the screen that opened it, and closing the guide hands the keyboard back to
  the widget that had it, so a filter can be typed without clicking twice;
* a readable page, not a log line, when a build has no copy of the guide. The
  same page links to the published guide, which opens only when the reader
  clicks it.

Guide *navigation* -- following a ``.md`` reference into another page, arriving
at a heading, a searchable index -- is #1130/#1132, because landing on
``filters.md#period`` needs the heading-slug rule #1129 validates; Qt's Markdown
importer turns headings into headings, not into named anchors, so there is no
anchor to scroll to until that rule is wired. What is done here is what one
document needs: an external link is handed to the desktop on an explicit click,
a fragment the document does define is scrolled to, and anything else is logged
instead of blanking the view.

The window is created lazily and only from :func:`show_help` or by a caller that
builds :class:`HelpReader` itself, which is how routing the Help buttons is left
to #1130 without leaving the reader unreachable.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QCloseEvent, QDesktopServices, QImage, QKeyEvent, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import help_links
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("help_reader")

#: The files a guide may pull in as an image, by suffix.
#:
#: A whitelist rather than a rejection list: the point is that a guide can only
#: ever cause an image read, never a stylesheet, a font or a data file.
IMAGE_SUFFIXES: Final[frozenset[str]] = frozenset({".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"})

#: Schemes a click may hand to the desktop. Everything else stays inside the page.
EXTERNAL_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https", "mailto"})

#: Opening size, and the smallest window that still shows a table.
DEFAULT_SIZE: Final[tuple[int, int]] = (900, 720)
MINIMUM_SIZE: Final[tuple[int, int]] = (420, 300)


class GuideBrowser(QTextBrowser):
    """A read-only Markdown view that reads only the images it is allowed to.

    ``requested_resources`` and ``served_resources`` record what the page asked
    for and what was handed to it, so a test or a visual review can tell "the
    screenshot is missing from this build" from "the guide never mentioned it".
    """

    def __init__(self, resource_root: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        #: The only directory a guide may load a resource from.
        self._resource_root = Path(resource_root).resolve()
        #: Every resource URL the rendered page asked for, in request order.
        self.requested_resources: list[QUrl] = []
        #: The subset of them that existed, inside the root, as an image.
        self.served_resources: list[QUrl] = []
        self.setObjectName("helpGuideBrowser")
        # Links are handled explicitly: Qt would otherwise navigate the view to a
        # page it cannot render and leave the reader looking at a blank pane.
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def render(self, markdown: str, *, base_dir: Path) -> None:
        """Show *markdown*, resolving its relative references against *base_dir*.

        Relative references are what the guides are written with -- ``images/x.png``
        beside the page -- so the document carries the page's directory as its base
        URL and the browser resolves every request against it before the
        containment check in :meth:`loadResource`.
        """
        document = self.document()
        document.setBaseUrl(_directory_url(base_dir))
        document.setMarkdown(markdown, QTextDocument.MarkdownDialectGitHub)
        self.scroll_to_start()

    def scroll_to_start(self) -> None:
        """Start a new guide on its first line, whatever the window size.

        ``setMarkdown`` leaves the document's cursor at the end, and a text
        browser keeps its cursor visible: the page opened on its last paragraph
        and jumped back there after every resize, so a reader arriving from Help
        saw the end of the guide. Moving the cursor to the first character is
        what makes the top stick -- setting the scrollbar alone loses the race
        against the layout that has not happened yet.
        """
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.setTextCursor(cursor)
        self.verticalScrollBar().setValue(0)

    def loadResource(self, resource_type: int, name: QUrl | str) -> Any:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Serve an image from the docs directory, and refuse everything else."""
        if int(resource_type) != int(QTextDocument.ResourceType.ImageResource):
            # Deliberately nothing: a guide is Markdown and images, so a stylesheet
            # or a user resource must not reach the file system at all.
            return None
        url = name if isinstance(name, QUrl) else QUrl(name)
        self.requested_resources.append(url)
        path = self._permitted_path(url)
        if path is None:
            log.warning("Refusing to load a guide resource from %s", url.toString())
            return None
        image = QImage(str(path))
        if image.isNull():
            log.warning("The guide image %s could not be read", path)
            return None
        self.served_resources.append(url)
        return image

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Escape closes the guide, so the reader never has to reach for the mouse."""
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.window().close()
            return
        super().keyPressEvent(event)

    def _permitted_path(self, url: QUrl) -> Path | None:
        """The file behind *url* when a guide is allowed to read it, else ``None``."""
        if not url.isLocalFile():
            return None
        try:
            candidate = Path(url.toLocalFile()).resolve()
        except (OSError, RuntimeError):  # a path too broken for the file system
            return None
        if not candidate.is_relative_to(self._resource_root):
            return None
        if candidate.suffix.lower() not in IMAGE_SUFFIXES:
            return None
        return candidate if candidate.is_file() else None


class HelpReader(QWidget):
    """One guide, in a window the reader can work beside (#1127).

    Not a dialog and not modal: ``QWidget`` with the ``Window`` flag keeps it out
    of the calling screen's modality, so the filters behind it stay usable. The
    instance is meant to be kept and re-shown; :func:`show_help` owns the one the
    application uses.
    """

    def __init__(
        self,
        docs_dir: Path | None = None,
        parent: QWidget | None = None,
        *,
        opener: Callable[[QUrl], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        #: Where guides are read from; ``help_links.DOCS_DIR`` unless injected.
        self._docs_dir = Path(docs_dir) if docs_dir is not None else help_links.DOCS_DIR
        #: How an external link is opened; injectable so a test never needs a desktop.
        self._opener: Callable[[QUrl], bool] = opener if opener is not None else QDesktopServices.openUrl
        #: The widget that had the keyboard when the guide opened, to give it back.
        self._return_focus: QWidget | None = None
        #: The topic whose guide is on screen; ``None`` when none was shown.
        self.topic_id: str | None = None

        self.setObjectName("helpReaderWindow")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setWindowTitle(_("FPDB Help"))
        self.resize(*DEFAULT_SIZE)
        self.setMinimumSize(*MINIMUM_SIZE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.browser = GuideBrowser(self._docs_dir, self)
        layout.addWidget(self.browser, 1)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(12, 8, 12, 12)
        buttons.addStretch(1)
        self.close_button = QPushButton(_("Close"))
        self.close_button.setObjectName("helpReaderCloseButton")
        self.close_button.setToolTip(_("Close the guide and go back to the screen it explains"))
        self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

        self.browser.anchorClicked.connect(self.follow_link)

    def show_topic(self, topic_id: str) -> bool:
        """Show the guide *topic_id* names; answer whether the guide itself opened.

        An id no screen offers is a caller's mistake and only logs, the way
        :func:`help_links.open_help` does. A listed topic whose file this build
        does not carry shows the readable "not installed" page and answers
        ``False``, so a caller can still tell the two apart while the reader
        always sees why nothing was read.
        """
        topic = help_links.help_topic(topic_id)
        if topic is None:
            log.warning("No guide is installed for help topic %r", topic_id)
            return False
        self._remember_focus()
        application_name = _("FPDB Help")
        self.setWindowTitle(f"{topic.title} — {application_name}")
        self.topic_id = None
        path = self._docs_dir / topic.filename
        if not path.is_file():
            log.info("Help topic %r has no local guide at %s", topic_id, path)
            self._show_missing_guide(topic)
            self._present()
            return False
        shown = self.show_document(path, title=topic.title)
        self.topic_id = topic.id if shown else None
        return shown

    def show_document(self, path: Path, *, title: str = "") -> bool:
        """Show the Markdown file at *path*; answer whether it could be read."""
        path = Path(path)
        self.topic_id = None
        self._remember_focus()
        if title:
            application_name = _("FPDB Help")
            self.setWindowTitle(f"{title} — {application_name}")
        try:
            markdown = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            log.exception("Could not read the guide %s", path)
            self._show_unreadable_guide(path)
            self._present()
            return False
        self.browser.render(markdown, base_dir=path.parent)
        self._present()
        return True

    def follow_link(self, url: QUrl) -> None:
        """Act on a clicked reference without ever blanking the page.

        External references are the reader's explicit choice, so they go to the
        desktop. A fragment goes to the anchor the document defines, if any.
        A reference into another guide is logged: paging between pages and
        landing on a heading is #1130, and a QTextBrowser left to itself would
        replace the guide with a blank view of a file it cannot render.
        """
        if url.scheme() in EXTERNAL_SCHEMES:
            # Nothing here fetches anything: the desktop opens it, or nothing opens.
            self._open_external(url)
            return
        if url.hasFragment() and not url.path():
            self.browser.scrollToAnchor(url.fragment())
            return
        log.info("Guide reference %s is not navigable yet; link paging arrives with #1130", url.toString())

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Answer Escape wherever in the window the focus happens to be.

        The browser answers Escape for the keys that reach it, and a key pressed
        while the footer button has the focus propagates here instead. Answering
        it at the window is what makes dismissal independent of which control
        was last clicked; the browser keeps its own handler for the page.
        """
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Hide instead of destroying, and hand the keyboard back to the caller."""
        event.accept()
        self.hide()
        self.restore_focus()

    def restore_focus(self) -> None:
        """Give the keyboard back to the widget that had it before the guide opened.

        The widget's own window is activated first: focus only reaches a widget
        whose window is active, and a reader who closed the guide to type in a
        filter should not have to click the screen behind it to be heard. A
        widget destroyed or hidden in the meantime is left alone -- the window it
        belonged to is gone, and focusing it would be a crash dressed up as a
        feature.
        """
        target, self._return_focus = self._return_focus, None
        if target is None:
            return
        try:
            if target.isVisible():
                target.window().activateWindow()
                target.setFocus(Qt.FocusReason.OtherFocusReason)
        except RuntimeError:  # the widget was destroyed while the guide was open
            log.debug("The widget to refocus after the guide no longer exists")

    def _remember_focus(self) -> None:
        """Record the caller's focused widget, once, before the guide takes over."""
        current = QApplication.focusWidget()
        if current is None or current is self or self.isAncestorOf(current):
            return
        self._return_focus = current

    def _present(self) -> None:
        """Show the window in front, with the keyboard on the page for reading."""
        self.show()
        self.raise_()
        self.activateWindow()
        self.browser.setFocus(Qt.FocusReason.OtherFocusReason)

    def _open_external(self, url: QUrl) -> None:
        try:
            self._opener(url)
        except Exception:  # intentional broad catch: Help must never raise into the UI
            log.exception("Could not open %s from the guide", url.toString())

    def _show_missing_guide(self, topic: help_links.HelpTopic) -> None:
        """A page that says why there is nothing to read, and where the guide is."""
        heading = _("This guide is not installed in this build")
        body = _("The guide %(filename)s is not part of this installation, so there is nothing to read here yet.") % {
            "filename": topic.filename
        }
        link = _("Read the published guide")
        markdown = f"# {heading}\n\n{body}\n\n[{link}]({help_links.published_url(topic)})\n"
        self.browser.render(markdown, base_dir=self._docs_dir)

    def _show_unreadable_guide(self, path: Path) -> None:
        """A page for a guide that is in the build but cannot be decoded."""
        heading = _("This guide could not be read")
        body = _("The file %(filename)s is part of this installation but could not be opened.") % {
            "filename": path.name
        }
        self.browser.render(f"# {heading}\n\n{body}\n", base_dir=self._docs_dir)


#: The window the application reuses; built on the first Help press, never before.
_READER: HelpReader | None = None


def show_help(topic_id: str) -> bool:
    """Show *topic_id* in the application's one reader; answer whether it opened.

    The window is created on the first call and reused afterwards, so pressing
    Help on three screens leaves one window behind, not three. The answer is the
    one :meth:`HelpReader.show_topic` gives: ``False`` for an unknown topic or a
    guide this build does not carry, in both cases with the reason on screen.
    """
    global _READER
    if _READER is None:
        _READER = HelpReader()
    return _READER.show_topic(topic_id)


def help_reader() -> HelpReader | None:
    """The reader the application reuses, or ``None`` before the first Help press."""
    return _READER


def close_help() -> None:
    """Close and forget the reused reader, so the next :func:`show_help` starts clean."""
    global _READER
    reader, _READER = _READER, None
    if reader is None:
        return
    reader.close()
    reader.deleteLater()


def _directory_url(path: Path) -> QUrl:
    """The base URL a document resolves its relative references against.

    Absolute, so a guide resolves its images whatever the working directory is,
    and ending in ``/`` so a relative reference is appended to the directory
    rather than replacing its last segment.
    """
    url = QUrl.fromLocalFile(str(Path(path).resolve()))
    if not url.path().endswith("/"):
        url.setPath(f"{url.path()}/")
    return url


__all__ = [
    "DEFAULT_SIZE",
    "EXTERNAL_SCHEMES",
    "IMAGE_SUFFIXES",
    "MINIMUM_SIZE",
    "GuideBrowser",
    "HelpReader",
    "close_help",
    "help_reader",
    "show_help",
]
