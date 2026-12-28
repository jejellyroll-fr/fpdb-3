"""Read a user guide in a window beside the screen it explains (#1127).

``help_topics`` says *which* guide belongs to a screen; this module is the thing
that shows it. The two are kept apart on purpose: the table stays importable
without Qt (a parser, a tool or a test reads it), and the window is only built
when somebody presses Help. Reading the table from ``help_topics`` rather than
from the routing module ``help_links`` is also what keeps the two from
importing each other.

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
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import (
    QCloseEvent,
    QDesktopServices,
    QImage,
    QKeyEvent,
    QKeySequence,
    QShortcut,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QPushButton,
    QSplitter,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import help_index, help_manifest, help_search, help_search_ui, help_topics
from fpdb_3_legacy.help_reader_zoom import ZoomReaderWidget, ZoomTextBrowser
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

#: How many stops the Back/Forward history keeps. A reader paging through guides
#: must not grow the stack without bound, and a self-referential link must not
#: spam it (#1130).
MAX_HISTORY: Final[int] = 50


@dataclass
class _Location:
    """One stop in the reader's history: a document and where within it.

    ``scroll`` is the scrollbar position to restore when Back/Forward returns
    here; ``fragment`` is the heading anchor to scroll to instead, when the
    navigation named one.
    """

    path: Path
    fragment: str = ""
    topic_id: str | None = None
    title: str = ""
    scroll: int = 0


class GuideBrowser(ZoomTextBrowser):
    """A read-only Markdown view that reads only the images it is allowed to.

    ``requested_resources`` and ``served_resources`` record what the page asked
    for and what was handed to it, so a test or a visual review can tell "the
    screenshot is missing from this build" from "the guide never mentioned it".
    """

    def __init__(self, resource_root: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._init_reading_zoom()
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
        self._prepare_reading_zoom()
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
        """Escape follows the window's dismissal order: the find bar first, then the close."""
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            window = self.window()
            if isinstance(window, HelpReader):
                window.dismiss_escape()
            else:
                window.close()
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


class HelpReader(ZoomReaderWidget):  # pylint: disable=too-many-instance-attributes  # Qt reader controls
    """One guide, in a window the reader can work beside (#1127).

    Not a dialog and not modal: ``QWidget`` with the ``Window`` flag keeps it out
    of the calling screen's modality, so the filters behind it stay usable. The
    instance is meant to be kept and re-shown; :func:`show_help` owns the one the
    application uses.
    """

    #: The global search dialog, created on first use (#1133).
    _search_dialog: help_search_ui.SearchDialog | None = None
    #: The cached global search index, built on first use (#1133).
    _search_index_cache: help_search.SearchIndex | None = None

    def __init__(
        self,
        docs_dir: Path | None = None,
        parent: QWidget | None = None,
        *,
        opener: Callable[[QUrl], bool] | None = None,
        resolver: help_manifest.BundleResolver | None = None,
    ) -> None:
        super().__init__(parent)
        #: The bundle resolver and the directory guides are read from (#1224).
        #: The resolver is ``None`` on the plain-directory path, where file
        #: existence decides everything; the directory falls back to
        #: ``help_topics.DOCS_DIR`` when no bundle was found.
        self._resolver, self._docs_dir = self._resolve_sources(docs_dir, resolver)
        #: How an external link is opened; injectable so a test never needs a desktop.
        self._opener: Callable[[QUrl], bool] = opener if opener is not None else QDesktopServices.openUrl
        #: The widget that had the keyboard when the guide opened, to give it back.
        self._return_focus: QWidget | None = None
        #: The topic whose guide is on screen; ``None`` when none was shown.
        self.topic_id: str | None = None
        #: Back/Forward history of shown documents, and the current stop (#1130).
        self._history: list[_Location] = []
        self._history_index: int = -1
        #: The document on screen, used to resolve a clicked relative reference.
        self._current_path: Path | None = None
        #: The section anchor of the page on screen, "" when none was named.
        self._current_anchor: str = ""
        #: Guard so syncing the tree selection to the page never recurses (#1132).
        self._tree_syncing: bool = False
        #: Tree items keyed by document path, to select the page on screen.
        self._tree_items: dict[Path, QTreeWidgetItem] = {}

        self.setObjectName("helpReaderWindow")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setWindowTitle(_("FPDB Help"))
        self.resize(*DEFAULT_SIZE)
        self.setMinimumSize(*MINIMUM_SIZE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # A navigation tree beside the page (#1132): the guide index on the
        # left, the document on the right, in a splitter so a narrow window can
        # collapse the tree. The footer buttons stay below both.
        layout.addWidget(self._build_body(), 1)
        layout.insertWidget(0, self._build_zoom_toolbar())
        self.find_bar = help_search_ui.FindBar(self.browser, self)
        layout.insertWidget(0, self.find_bar)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(12, 8, 12, 12)
        buttons.setSpacing(6)
        # History and home are icon buttons with keyboard shortcuts rather than
        # new translatable labels (#1130); accessible labelling is the P2 slice
        # (#1134). "Open online" reuses the translated string the missing-guide
        # page already offers, so the catalogues need no new entry.
        self.back_button = self._icon_button(QStyle.StandardPixmap.SP_ArrowBack, "helpReaderBackButton", self.go_back)
        self.forward_button = self._icon_button(
            QStyle.StandardPixmap.SP_ArrowForward, "helpReaderForwardButton", self.go_forward
        )
        self.home_button = self._icon_button(QStyle.StandardPixmap.SP_DirHomeIcon, "helpReaderHomeButton", self.go_home)
        buttons.addWidget(self.back_button)
        buttons.addWidget(self.forward_button)
        buttons.addWidget(self.home_button)
        buttons.addStretch(1)
        self.search_button = help_search_ui.make_search_button(self.open_search_dialog)
        buttons.addWidget(self.search_button)
        self.open_online_button = QPushButton(_("Read the published guide"))
        self.open_online_button.setObjectName("helpReaderOpenOnlineButton")
        self.open_online_button.clicked.connect(self.open_online)
        buttons.addWidget(self.open_online_button)
        self.close_button = QPushButton(_("Close"))
        self.close_button.setObjectName("helpReaderCloseButton")
        self.close_button.setToolTip(_("Close the guide and go back to the screen it explains"))
        self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

        self.browser.anchorClicked.connect(self.follow_link)
        self._add_shortcuts()
        self._update_nav_buttons()

    @staticmethod
    def _resolve_sources(
        docs_dir: Path | None, resolver: help_manifest.BundleResolver | None
    ) -> tuple[help_manifest.BundleResolver | None, Path]:
        """The resolver and the directory the reader reads guides from (#1224).

        ``docs_dir`` and ``resolver`` are mutually exclusive: a plain directory
        keeps the file-existence behaviour, a resolver wires the bundle. With
        neither, the production default discovers the bundle -- a source
        checkout's ``docs/`` or a packaged build's staged tree, found from the
        application's own locations, never from the working directory -- and
        falls back to ``help_topics.DOCS_DIR`` when nothing was found.
        """
        if docs_dir is not None and resolver is not None:
            raise ValueError("pass either docs_dir or resolver, not both")
        if docs_dir is not None:
            return None, Path(docs_dir)
        wired = resolver if resolver is not None else help_manifest.BundleResolver()
        staged = wired.docs_dir
        return wired, staged if staged is not None else help_topics.DOCS_DIR

    def set_opener(self, opener: Callable[[QUrl], bool]) -> None:
        """Route external navigation through *opener* (injectable for tests).

        The opener is used only for deliberate external navigation -- an
        external link the reader clicks, or the explicit "Open online" action.
        Displaying a local guide never touches it.
        """
        self._opener = opener

    def show_topic(self, topic_id: str, *, anchor: str = "") -> bool:
        """Show the guide *topic_id* names; answer whether the guide itself opened.

        An id no screen offers is a caller's mistake and only logs, the way
        :func:`help_links.open_help` does. A listed topic whose file this build
        does not carry shows the readable "not installed" page and answers
        ``False``, so a caller can still tell the two apart while the reader
        always sees why nothing was read. When a bundle resolver is wired
        (#1224), the document comes from the bundle's manifest rather than from
        the docs directory listing.

        ``anchor`` is the section to scroll to inside the guide (the glossary
        links of #1137 name one); empty shows the guide from the top, and an
        anchor the document does not carry is ignored rather than erroring.
        """
        topic = help_topics.help_topic(topic_id)
        if topic is None:
            log.warning("No guide is installed for help topic %r", topic_id)
            return False
        self._remember_focus()
        application_name = _("FPDB Help")
        self.setWindowTitle(f"{topic.title} — {application_name}")
        self.topic_id = None
        path = self._topic_path(topic)
        if path is None:
            self._show_missing_guide(topic)
            self._present()
            return False
        self._begin_navigation()
        shown = self._render(path, fragment=anchor)
        self.topic_id = topic.id if shown else None
        if shown:
            self._record(path, fragment=anchor, topic_id=topic.id, title=topic.title)
        return shown

    def _topic_path(self, topic: help_topics.HelpTopic) -> Path | None:
        """The file *topic*'s guide reads from, or ``None`` when not carried.

        With a resolver wired (#1224) the manifest decides: a guide that is
        absent, unlisted or hash-mismatched is not carried, and every diagnostic
        is logged rather than silently ignored. Without one, file existence in
        the docs directory decides, as before.
        """
        if self._resolver is None:
            path = self._docs_dir / topic.filename
            if not path.is_file():
                log.info("Help topic %r has no local guide at %s", topic.id, path)
                return None
            return path
        resolution = self._resolver.resolve_topic(topic.id)
        if resolution is None:
            log.warning("No guide is installed for help topic %r", topic.id)
            return None
        for diagnostic in resolution.diagnostics:
            log.warning("Help topic %r: %s", topic.id, diagnostic.render())
        if resolution.document is None:
            log.info("Help topic %r is not carried by this build's bundle", topic.id)
            return None
        return resolution.document

    def show_document(self, path: Path, *, title: str = "") -> bool:
        """Show the Markdown file at *path*; answer whether it could be read."""
        path = Path(path)
        self.topic_id = None
        self._remember_focus()
        if title:
            application_name = _("FPDB Help")
            self.setWindowTitle(f"{title} — {application_name}")
        self._begin_navigation()
        shown = self._render(path)
        if shown:
            self._record(path, title=title)
        return shown

    def _render(self, path: Path, *, fragment: str = "") -> bool:
        """Read and render *path*, scrolling to *fragment* or to the top.

        The single place a document reaches the page. It records no history
        itself, so Back/Forward re-showing a stop does not grow the stack, and
        it remembers the path so a clicked relative reference resolves against
        the document on screen. Answers whether the file could be read.
        """
        try:
            markdown = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            log.exception("Could not read the guide %s", path)
            self._show_unreadable_guide(path)
            self._present()
            return False
        self._current_path = path
        self._current_anchor = fragment
        self.browser.render(markdown, base_dir=path.parent)
        if fragment:
            self._scroll_to_fragment(fragment)
        if self.find_bar.isVisible():
            self.find_bar.refresh()
        self._present()
        self._sync_tree_selection()
        return True

    # -- navigation tree (#1132) ---------------------------------------------

    def _build_body(self) -> QSplitter:
        """The navigation tree beside the page, in a splitter (#1132).

        Builds the sidebar and the browser and wires the tree's activation
        signals; the caller adds the returned splitter to the layout. Kept out
        of ``__init__`` so the constructor stays within its statement budget.
        """
        self.sidebar = QTreeWidget(self)
        self.sidebar.setObjectName("helpReaderSidebar")
        self.sidebar.setHeaderHidden(True)
        self.browser = GuideBrowser(self._docs_dir, self)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self.sidebar)
        splitter.addWidget(self.browser)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setCollapsible(0, True)  # a narrow window can hide the tree (#1132)
        splitter.setSizes([240, 660])
        self._build_tree()
        self.sidebar.itemClicked.connect(self._on_tree_clicked)
        self.sidebar.itemActivated.connect(self._on_tree_clicked)  # keyboard Enter
        return splitter

    def _build_tree(self) -> None:
        """Populate the navigation tree from the registry and the documents.

        The five user guides come first, each expandable to its sections; the
        advanced references reachable from them sit under a collapsible
        Reference group, which is what distinguishes them from the user guides.
        A guide the build does not carry is shown disabled, so an incomplete
        build still shows the shape of the catalog -- file existence decides
        normally, the bundle manifest when a resolver is wired (#1224).
        """
        self.sidebar.clear()
        self._tree_items = {}
        topics = help_topics.help_topics()
        verdicts = self._bundle_verdicts()
        for guide in help_index.user_guides(self._docs_dir, topics):
            if guide.topic_id in verdicts:
                guide = replace(guide, installed=verdicts[guide.topic_id])
            self._add_guide_item(guide, parent=None, topic_id=guide.topic_id)
        references = help_index.advanced_references(self._docs_dir, topics)
        if references:
            group = QTreeWidgetItem(self.sidebar, [_("Reference")])
            group.setFlags(group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            for guide in references:
                self._add_guide_item(guide, parent=group, topic_id=None)
            group.setExpanded(False)

    def _bundle_verdicts(self) -> dict[str, bool]:
        """Which landing topics the wired bundle carries, from the resolver (#1224).

        File existence decides when no resolver is wired. A packaged build must
        trust the manifest instead: a guide whose bytes no longer match the
        manifest's hash is not installed, whatever the directory listing says,
        and every missing-resource diagnostic is logged here.
        """
        if self._resolver is None:
            return {}
        verdicts: dict[str, bool] = {}
        for resolution in self._resolver.resolve_all():
            for diagnostic in resolution.diagnostics:
                log.warning("Help bundle: %s", diagnostic.render())
            verdicts[resolution.topic.id] = resolution.document is not None
        return verdicts

    def _add_guide_item(self, guide: help_index.Guide, parent: QTreeWidgetItem | None, topic_id: str | None) -> None:
        """Add one guide and its sections to the tree, remembering the items."""
        item = QTreeWidgetItem(parent if parent is not None else self.sidebar, [guide.title])
        item.setData(0, Qt.ItemDataRole.UserRole, {"path": guide.path, "anchor": "", "topic_id": topic_id})
        if not guide.installed:
            item.setDisabled(True)
        self._tree_items[guide.path] = item
        for section in guide.sections:
            if section.level < 2:
                continue  # the level-1 heading is the guide's own title
            child = QTreeWidgetItem(item, [section.title])
            child.setData(
                0, Qt.ItemDataRole.UserRole, {"path": guide.path, "anchor": section.anchor, "topic_id": topic_id}
            )

    def _on_tree_clicked(self, item: QTreeWidgetItem) -> None:
        """Navigate to the guide or section a tree item names."""
        if self._tree_syncing:
            return
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return  # the Reference group header, which names no page
        self._open_tree_target(data["path"], data["anchor"], data["topic_id"])

    def _open_tree_target(self, path: Path, anchor: str, topic_id: str | None) -> None:
        """Show the document a tree item names, scrolling to its section."""
        topic = help_topics.help_topic(topic_id) if topic_id else None
        title = topic.title if topic is not None else help_index.title_of(path)
        if path == self._current_path:
            if anchor:
                if anchor != self._current_anchor:
                    # Changing section inside the current document is a real
                    # stop: record it, so Back/Forward restore the section the
                    # reader actually left instead of the stale first anchor.
                    self._begin_navigation()
                    self._record(path, fragment=anchor, topic_id=topic_id, title=title)
                self._current_anchor = anchor
                self._scroll_to_fragment(anchor)
                self._sync_tree_selection()
            return
        self._remember_focus()
        self._begin_navigation()
        shown = self._render(path, fragment=anchor)
        if shown:
            self.topic_id = topic_id
            application_name = _("FPDB Help")
            self.setWindowTitle(f"{title} — {application_name}")
            self._record(path, fragment=anchor, topic_id=topic_id, title=title)

    def _sync_tree_selection(self) -> None:
        """Highlight the page on screen in the tree, without recursion.

        ``setCurrentItem`` emits ``currentItemChanged``, not ``itemClicked``, so
        programmatic selection never re-enters the click handler; the flag is a
        second guard for any handler wired to selection changes later.
        """
        if self._tree_syncing:
            return
        self._tree_syncing = True
        try:
            self.sidebar.blockSignals(True)
            item = self._tree_items.get(self._current_path) if self._current_path else None
            if item is not None and self._current_anchor:
                for row in range(item.childCount()):
                    child = item.child(row)
                    data = child.data(0, Qt.ItemDataRole.UserRole)
                    if data and data["anchor"] == self._current_anchor:
                        item = child
                        break
            self.sidebar.setCurrentItem(item)
        finally:
            self.sidebar.blockSignals(False)
            self._tree_syncing = False

    # -- history navigation (#1130) ----------------------------------------

    def _icon_button(self, icon: QStyle.StandardPixmap, name: str, slot: Callable[[], None]) -> QPushButton:
        """A language-neutral icon button, so navigation needs no new label."""
        button = QPushButton(self.style().standardIcon(icon), "", self)
        button.setObjectName(name)
        button.setFlat(True)
        button.clicked.connect(slot)
        return button

    def _add_shortcuts(self) -> None:
        """Keyboard routes for Back/Forward/Home, so paging needs no mouse."""
        for key, slot in (
            (QKeySequence.StandardKey.Back, self.go_back),
            (QKeySequence.StandardKey.Forward, self.go_forward),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(slot)
        home = QShortcut(QKeySequence("Alt+Home"), self)
        home.activated.connect(self.go_home)
        find = QShortcut(QKeySequence.StandardKey.Find, self)
        find.activated.connect(self.find_bar.open_bar)

    def _begin_navigation(self) -> None:
        """Save the current stop's scroll position before leaving it."""
        if 0 <= self._history_index < len(self._history):
            self._history[self._history_index].scroll = self.browser.verticalScrollBar().value()

    def _record(self, path: Path, *, fragment: str = "", topic_id: str | None = None, title: str = "") -> None:
        """Push a shown document onto the history, dropping any forward stops.

        Re-showing the stop already on screen -- a self-referential link -- is
        not stacked as a duplicate, which is what keeps a link loop from growing
        the history without bound; the stack is also capped at MAX_HISTORY.
        """
        current = self._history[self._history_index] if 0 <= self._history_index < len(self._history) else None
        if current is not None and current.path == path and current.fragment == fragment:
            return
        del self._history[self._history_index + 1 :]
        self._history.append(_Location(path=path, fragment=fragment, topic_id=topic_id, title=title))
        if len(self._history) > MAX_HISTORY:
            del self._history[0]
        self._history_index = len(self._history) - 1
        self._update_nav_buttons()

    def go_back(self) -> None:
        """Return to the previous stop, restoring where the reader was."""
        self._step(-1)

    def go_forward(self) -> None:
        """Return to the next stop, restoring where the reader was."""
        self._step(1)

    def go_home(self) -> None:
        """Return to the first guide the reader opened."""
        if not self._history:
            return
        self._begin_navigation()
        self._history_index = 0
        self._restore(self._history[0])

    def _step(self, delta: int) -> None:
        target = self._history_index + delta
        if not 0 <= target < len(self._history):
            return
        self._begin_navigation()
        self._history_index = target
        self._restore(self._history[target])

    def _restore(self, location: _Location) -> None:
        """Re-show a history stop, restoring its fragment or scroll position."""
        shown = self._render(location.path, fragment=location.fragment)
        self.topic_id = location.topic_id if shown else None
        if shown and location.title:
            application_name = _("FPDB Help")
            self.setWindowTitle(f"{location.title} — {application_name}")
        if shown and not location.fragment and location.scroll:
            self.browser.verticalScrollBar().setValue(location.scroll)
        self._update_nav_buttons()

    def _published_url_for(self, topic: help_topics.HelpTopic) -> str:
        """The published guide URL for *topic*: release-pinned in a packaged build.

        A packaged build falls back online to the guide *as it was when the
        build was cut* -- the manifest-pinned URL (#1128), not the moving
        development branch. A source checkout keeps the moving URL, which is
        what a developer reading the latest docs expects.
        """
        if self._resolver is not None and self._resolver.packaged:
            resolution = self._resolver.resolve_topic(topic.id)
            if resolution is not None:
                return resolution.fallback_url
        return help_topics.published_url(topic)

    def open_online(self) -> None:
        """Open the current guide's published page -- an explicit choice.

        This is the one reader action that leaves the application, and it only
        ever happens because the reader clicked it; nothing here fetches.
        """
        topic = help_topics.help_topic(self.topic_id) if self.topic_id else None
        if topic is None:
            log.info("Open online: no topic is on screen")
            return
        self._open_external(QUrl(self._published_url_for(topic)))

    def open_search_dialog(self) -> None:
        """Show the global search dialog, building the index on first use (#1133)."""
        if self._search_dialog is None:
            self._search_dialog = help_search_ui.SearchDialog(self.search_index, self.open_search_result, self)
        self._search_dialog.popup()

    def open_search_result(self, doc_id: str, anchor: str) -> None:
        """Open a global-search result: its guide, scrolled to the section (#1133).

        The result names a registry filename relative to the docs directory; the
        same bundle verdict as every other navigation applies, so a guide the
        manifest rejects shows its not-installed page instead of rendering.
        """
        path = (self._docs_dir / doc_id).resolve()
        if not path.is_relative_to(self._docs_dir.resolve()):
            log.warning("Search result %r escapes the docs directory", doc_id)
            return
        if self._resolver is not None and not self._resolver.carries(path):
            self._reject_bundle_target(path)
            return
        topic = next((t for t in help_topics.help_topics() if t.filename == doc_id), None)
        self._open_tree_target(path, anchor, topic.id if topic is not None else None)

    @property
    def search_index(self) -> help_search.SearchIndex:
        """The global index over the carried guides, built once per reader (#1133)."""
        if self._search_index_cache is None:
            carried = self._resolver.carries if self._resolver is not None else None
            documents = help_search.corpus_documents(self._docs_dir, carried)
            self._search_index_cache = help_search.SearchIndex(documents)
        return self._search_index_cache

    def _update_nav_buttons(self) -> None:
        """Enable Back/Forward/Home only when there is a stop to move to."""
        self.back_button.setEnabled(self._history_index > 0)
        self.forward_button.setEnabled(0 <= self._history_index < len(self._history) - 1)
        self.home_button.setEnabled(bool(self._history))

    def _scroll_to_fragment(self, fragment: str) -> bool:
        """Scroll to the heading whose slug matches *fragment*; answer whether found.

        Qt's Markdown importer renders headings but names no anchors for them,
        so the reader walks the document's heading blocks and matches the slug
        rule #1129 validates, numbering repeated headings the same way.
        """
        if not fragment:
            return False
        document = self.browser.document()
        seen: dict[str, int] = {}
        block = document.begin()
        while block.isValid():
            if block.blockFormat().headingLevel() > 0:
                base = help_index.slugify(block.text())
                if base in seen:
                    seen[base] += 1
                    slug = f"{base}-{seen[base]}"
                else:
                    seen[base] = 0
                    slug = base
                if slug == fragment:
                    cursor = self.browser.textCursor()
                    cursor.setPosition(block.position())
                    self.browser.setTextCursor(cursor)
                    self.browser.ensureCursorVisible()
                    return True
            block = block.next()
        log.info("No heading anchored %r in the current guide", fragment)
        return False

    def _resolve_local(self, url: QUrl) -> Path | None:
        """The local Markdown file *url* names, inside the docs dir, else None."""
        if url.isLocalFile():
            candidate = Path(url.toLocalFile())
        else:
            base = self._current_path.parent if self._current_path else self._docs_dir
            candidate = base / url.path()
        try:
            candidate = candidate.resolve()
        except (OSError, RuntimeError):
            return None
        if not candidate.is_relative_to(self._docs_dir.resolve()):
            return None
        if candidate.suffix.lower() not in (".md", ".markdown"):
            return None
        return candidate if candidate.is_file() else None

    def _navigate_to(self, path: Path, *, fragment: str = "") -> None:
        """Follow a cross-file reference to *path*, recording the stop.

        When a bundle resolver is wired (#1224), the target must be carried by
        the bundle with intact bytes: a guide the manifest rejects cannot be
        opened through another guide's link either. A rejected landing topic
        shows the same not-installed page direct access shows; any other
        rejected target is logged and left unopened.
        """
        if self._resolver is not None and not self._resolver.carries(path):
            self._reject_bundle_target(path)
            return
        self._remember_focus()
        self._begin_navigation()
        shown = self._render(path, fragment=fragment)
        if shown:
            self.topic_id = None
            self._record(path, fragment=fragment)

    def _reject_bundle_target(self, path: Path) -> None:
        """Refuse a cross-document target the wired bundle does not carry (#1224)."""
        topic = next((t for t in help_topics.help_topics() if t.filename == path.name), None)
        if topic is not None:
            log.info("Help topic %r is not carried by this build's bundle", topic.id)
            self.show_topic(topic.id)
            return
        log.warning("Guide reference %s is not carried by this build's bundle", path)

    def _follow_in_page_anchor(self, fragment: str) -> None:
        """Scroll to a section of the guide on screen, recording the stop (#1243).

        Same bookkeeping as a tree click on another section of the current
        document: an in-page link is a real navigation stop, so Back/Forward
        restore the section the reader actually left instead of the stale
        first anchor. Re-clicking the section already on screen only scrolls,
        the duplicate guard in :meth:`_record` keeping the stack from growing.
        """
        if self._current_path is None:
            self._scroll_to_fragment(fragment)
            return
        if fragment != self._current_anchor:
            self._begin_navigation()
            topic = help_topics.help_topic(self.topic_id) if self.topic_id else None
            title = topic.title if topic is not None else help_index.title_of(self._current_path)
            self._record(self._current_path, fragment=fragment, topic_id=self.topic_id, title=title)
        self._current_anchor = fragment
        self._scroll_to_fragment(fragment)
        self._sync_tree_selection()

    def follow_link(self, url: QUrl) -> None:
        """Act on a clicked reference without ever blanking the page (#1130).

        External references are the reader's explicit choice, so they go to the
        desktop opener. An in-page fragment scrolls to the heading it names and
        records the section as a history stop (#1243). A
        reference into another guide is followed locally -- the target must be a
        Markdown file inside the docs directory, resolved against the document
        on screen -- landing on its section when a fragment is named. Anything
        else is logged rather than replacing the page with a blank view.
        """
        if url.scheme() in EXTERNAL_SCHEMES:
            # Nothing here fetches anything: the desktop opens it, or nothing opens.
            self._open_external(url)
            return
        fragment = url.fragment()
        if not url.path():
            if fragment:
                self._follow_in_page_anchor(fragment)
            return
        target = self._resolve_local(url)
        if target is None:
            log.info("Guide reference %s is not a local guide", url.toString())
            return
        self._navigate_to(target, fragment=fragment)

    def dismiss_escape(self) -> None:
        """Escape dismisses the find bar first, else closes the reader.

        The guide browser delegates its own Escape here, so the order is the
        same whichever control was last clicked.
        """
        if self.find_bar.isVisible():
            self.find_bar.close_bar()
            return
        self.close()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Answer Escape wherever in the window the focus happens to be."""
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.dismiss_escape()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Hide instead of destroying, and hand the keyboard back to the caller."""
        event.accept()
        if self._search_dialog is not None:
            self._search_dialog.hide()
        self.find_bar.close_bar()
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

    def _show_missing_guide(self, topic: help_topics.HelpTopic) -> None:
        """A page that says why there is nothing to read, and where the guide is.

        The offered link is the release-pinned published URL in a packaged
        build (#1224), the moving-branch one everywhere else.
        """
        heading = _("This guide is not installed in this build")
        body = _("The guide %(filename)s is not part of this installation, so there is nothing to read here yet.") % {
            "filename": topic.filename
        }
        link = _("Read the published guide")
        markdown = f"# {heading}\n\n{body}\n\n[{link}]({self._published_url_for(topic)})\n"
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


def show_help(topic_id: str, *, anchor: str = "", opener: Callable[[QUrl], bool] | None = None) -> bool:
    """Show *topic_id* in the application's one reader; answer whether it opened.

    The window is created on the first call and reused afterwards, so pressing
    Help on three screens leaves one window behind, not three. The answer is the
    one :meth:`HelpReader.show_topic` gives: ``False`` for an unknown topic or a
    guide this build does not carry, in both cases with the reason on screen.

    ``anchor`` is the section of the guide to scroll to, passed through to
    :meth:`HelpReader.show_topic`.

    ``opener`` routes the reader's external navigation (external links, "Open
    online"); when given on a later call it replaces the opener the reused
    window was built with, so a test can steer each call.
    """
    global _READER
    if _READER is None:
        _READER = HelpReader(opener=opener)
    elif opener is not None:
        _READER.set_opener(opener)
    return _READER.show_topic(topic_id, anchor=anchor)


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
    "MAX_HISTORY",
    "MINIMUM_SIZE",
    "GuideBrowser",
    "HelpReader",
    "close_help",
    "help_reader",
    "show_help",
]
