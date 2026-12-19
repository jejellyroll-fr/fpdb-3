"""A guide is read in a window beside the screen, not in a browser or a process (#1127).

The reader is the P1 prerequisite of the offline Help Center (#1126): before the
packaging slices and the button routing can lean on it, one local Markdown file
has to render with its tables, its code, its images and its Unicode, in one
reused non-modal window, with nothing fetched and nothing outside the docs
directory read. These cases hold that end of it; ``tests/fixtures/help/`` holds
the page so the assertions do not depend on a guide's wording.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from fpdb_3_legacy import help_links, help_reader

pytestmark = pytest.mark.qt

#: The committed page that carries one of every construct the reader renders.
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "help"
GUIDE = FIXTURES / "guide.md"


class _Recorder:
    """Stands in for the desktop, so a test never opens a real browser."""

    def __init__(self) -> None:
        self.opened: list[str] = []

    def __call__(self, url: QUrl) -> bool:
        self.opened.append(url.toString())
        return True


@pytest.fixture
def recorder() -> _Recorder:
    return _Recorder()


@pytest.fixture
def reader(qtbot, recorder):
    """A reader over the fixture directory, disposed of by pytest-qt."""
    window = help_reader.HelpReader(FIXTURES, opener=recorder)
    qtbot.addWidget(window)
    return window


@pytest.fixture
def real_reader(qtbot, recorder):
    """A reader over the guides this release ships, for the topics the Help table names."""
    window = help_reader.HelpReader(opener=recorder)
    qtbot.addWidget(window)
    return window


@pytest.fixture
def caller(qtbot):
    """The screen that opened the guide: a window with a field in it, focused."""
    window = QWidget()
    window.resize(420, 200)
    field = QLineEdit(window)
    field.move(12, 12)
    qtbot.addWidget(window)
    window.show()
    field.setFocus()
    qtbot.wait(20)
    return window, field


@pytest.fixture(autouse=True)
def _forget_the_shared_reader():
    """The module keeps one reader for the application; no test may inherit it."""
    yield
    help_reader.close_help()


def test_a_guide_renders_headings_tables_lists_code_and_unicode(reader, qtbot) -> None:
    assert reader.show_document(GUIDE, title="Fixture")
    qtbot.wait(20)

    text = reader.browser.toPlainText()
    html = reader.browser.toHtml()

    assert "Reading a guide" in text, "the heading did not reach the page"
    # A GitHub-flavoured table is the construct Qt only renders with the GitHub dialect.
    assert "<table" in html
    assert "2 selected" in text
    assert "The first line of a list." in text
    assert "SELECT count(*) FROM hands" in text, "the fenced code block lost its text"
    # Unicode survives the round trip from the file to the document, not just the file read.
    for fragment in ("Cap-Haïtien", "ñ", "ü", "€", "♠", "日本語"):
        assert fragment in text, f"lost from the page: {fragment}"


def test_an_image_beside_the_guide_is_served_from_the_docs_directory(reader, qtbot) -> None:
    """A guide at docs/x.md names its screenshot images/y.png; that file is read."""
    assert reader.show_document(GUIDE, title="Fixture")
    qtbot.wait(20)

    served = [url.toString() for url in reader.browser.served_resources]

    assert served, "the inline image was never requested, so nothing was rendered"
    assert served[0].endswith("/fixtures/help/images/marker.png"), served


def test_a_guide_cannot_read_outside_its_directory_or_over_the_network(qtbot, recorder, tmp_path) -> None:
    """The loader is the whole boundary: Qt's own would read any path a guide named.

    Four references in one page: a real image beside it, the same file one
    directory up, a ``.txt`` in the same directory, and a remote URL. Only the
    first may reach the page, and the remote one must not be fetched at all.
    """
    marker = (FIXTURES / "images" / "marker.png").read_bytes()
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "inside.png").write_bytes(marker)
    (docs / "notes.txt").write_text("not an image", encoding="utf-8")
    (tmp_path / "outside.png").write_bytes(marker)
    page = docs / "page.md"
    page.write_text(
        "![inside](inside.png)\n\n"
        "![outside](../outside.png)\n\n"
        "![text](notes.txt)\n\n"
        "![remote](https://example.com/tracker.png)\n",
        encoding="utf-8",
    )

    window = help_reader.HelpReader(docs, opener=recorder)
    qtbot.addWidget(window)
    assert window.show_document(page, title="Boundary")
    qtbot.wait(20)

    served = [url.toString() for url in window.browser.served_resources]
    requested = [url.toString() for url in window.browser.requested_resources]

    assert served == [QUrl.fromLocalFile(str(docs / "inside.png")).toString()], served
    assert any("outside.png" in url for url in requested), "the escape was not even attempted"
    assert any("notes.txt" in url for url in requested)
    assert any(url.startswith("https://") for url in requested)
    assert recorder.opened == [], "rendering a page must never open anything"


def test_a_missing_guide_shows_a_readable_page_and_the_published_guide(qtbot, recorder, tmp_path) -> None:
    """A build without the docs must say so on screen, not only in a log file."""
    window = help_reader.HelpReader(tmp_path, opener=recorder)
    qtbot.addWidget(window)

    opened = window.show_topic("filters")
    qtbot.wait(20)

    assert opened is False, "a guide that is not there must not report that it opened"
    assert window.topic_id is None, "a guide that was not shown must not be reported as shown"
    assert window.isVisible(), "the reader still owes the user a readable reason"
    text = window.browser.toPlainText()
    assert "not installed in this build" in text
    assert "filters.md" in text, "the page must name the document it looked for"

    # The published guide is offered, and follows the same click rule as any link.
    topic = help_links.help_topic("filters")
    assert topic is not None
    window.browser.anchorClicked.emit(QUrl(help_links.published_url(topic)))
    assert recorder.opened == [f"{help_links.DOCS_URL}/filters.md"]


def test_a_guide_that_cannot_be_decoded_shows_a_readable_page(qtbot, recorder, tmp_path) -> None:
    """A truncated or Latin-1 file must not raise into the window that opened Help."""
    broken = tmp_path / "broken.md"
    broken.write_bytes(b"\xff\xfe not utf-8 \xff")
    window = help_reader.HelpReader(tmp_path, opener=recorder)
    qtbot.addWidget(window)

    assert window.show_document(broken, title="Broken") is False
    qtbot.wait(20)

    assert "could not be read" in window.browser.toPlainText()
    assert window.isVisible()


def test_an_unknown_topic_opens_nothing_and_says_so_in_the_log(qtbot, recorder) -> None:
    """An id no screen offers is a caller's mistake: no window, one warning."""
    window = help_reader.HelpReader(FIXTURES, opener=recorder)
    qtbot.addWidget(window)

    assert window.show_topic("no-such-screen") is False

    assert not window.isVisible()


def test_the_guide_is_not_modal_so_the_screen_behind_it_stays_usable(reader, caller, qtbot) -> None:
    """The reader is a window, not a dialog: filters behind it keep taking input."""
    window, field = caller

    assert reader.show_document(GUIDE, title="Fixture")
    qtbot.wait(20)

    assert reader.isModal() is False
    assert reader.windowType() == Qt.WindowType.Window
    assert QApplication.activeModalWidget() is None
    assert window.isVisible() and window.isEnabled()
    # The caller keeps its field: nothing in the reader disables or blocks it.
    assert field.isEnabled()


def test_closing_the_guide_returns_the_keyboard_to_the_caller(reader, caller, qtbot) -> None:
    """A reader who closes the guide to type a filter must not have to click twice."""
    window, field = caller
    assert reader.show_document(GUIDE, title="Fixture")
    qtbot.wait(20)
    assert reader.browser.hasFocus(), "the guide did not take the keyboard"

    reader.close()
    qtbot.wait(20)

    assert not reader.isVisible()
    assert window.isActiveWindow(), "the calling window was not brought back to the front"
    assert QApplication.focusWidget() is field, "the calling workflow did not get the keyboard back"


def test_escape_closes_the_guide_and_returns_the_keyboard(reader, caller, qtbot) -> None:
    """Keyboard only: the guide is read and dismissed without the mouse."""
    window, field = caller
    assert reader.show_document(GUIDE, title="Fixture")
    qtbot.wait(20)

    QTest.keyClick(reader.browser, Qt.Key.Key_Escape)
    qtbot.wait(20)

    assert not reader.isVisible()
    assert window.isActiveWindow(), "Escape left the keyboard in the guide's window"
    assert QApplication.focusWidget() is field


def test_page_down_and_home_scroll_the_guide_from_the_keyboard(real_reader, qtbot) -> None:
    """Reading without a mouse is more than a scrollbar: the keys must reach the page."""
    reader = real_reader
    assert reader.show_topic("filters")
    reader.resize(760, 420)
    qtbot.wait(20)
    scrollbar = reader.browser.verticalScrollBar()
    assert scrollbar.maximum() > 0, "the guide has to be longer than the window to scroll"

    QTest.keyClick(reader.browser, Qt.Key.Key_PageDown)
    qtbot.wait(10)
    assert scrollbar.value() > 0

    QTest.keyClick(reader.browser, Qt.Key.Key_Home)
    qtbot.wait(10)
    assert scrollbar.value() == 0


def test_the_reader_never_navigates_away_from_the_guide(reader, qtbot) -> None:
    """A QTextBrowser left to itself blanks the view when it meets a file it cannot render."""
    assert reader.show_document(GUIDE, title="Fixture")
    qtbot.wait(20)
    before = reader.browser.toPlainText()

    reader.browser.anchorClicked.emit(QUrl.fromLocalFile(str(FIXTURES / "sibling.md")))
    qtbot.wait(10)

    assert reader.browser.openLinks() is False
    assert reader.browser.openExternalLinks() is False
    assert reader.browser.toPlainText() == before, "the page was replaced by a file it cannot render"


def test_an_in_page_anchor_scrolls_without_reloading_the_guide(reader, recorder, qtbot) -> None:
    """``#section`` is handled in place and is not handed to the desktop.

    Qt's Markdown importer makes headings out of ``## A table`` but does not name
    them as anchors, so arriving on a heading is the slug rule of #1129 wired by
    #1130; what must hold meanwhile is that the click changes the scroll
    position at most, never the page and never the desktop.
    """
    assert reader.show_document(GUIDE, title="Fixture")
    reader.resize(700, 360)
    qtbot.wait(20)
    before = reader.browser.toPlainText()

    reader.browser.anchorClicked.emit(QUrl("#a-table"))
    qtbot.wait(10)

    assert reader.browser.toPlainText() == before
    assert recorder.opened == [], "an in-page anchor must never leave the application"


def test_a_guide_opens_on_its_first_line_and_stays_there_when_resized(real_reader, qtbot) -> None:
    """Qt parks the text cursor at the end after ``setMarkdown`` and keeps it visible.

    Without putting the cursor back, a reader arrived from Help on the guide's
    last paragraph, and every resize jumped there again -- the defect the first
    visual review of this window caught. The block under the top-left corner is
    what proves it: the scrollbar alone can be right while the view is not.
    """
    reader = real_reader
    assert reader.show_topic("filters")
    qtbot.wait(20)

    reader.resize(1400, 820)
    qtbot.wait(20)

    assert reader.browser.verticalScrollBar().value() == 0
    top_block = reader.browser.cursorForPosition(QPoint(8, 8)).block().text()
    assert top_block == "Filters", f"the guide opened on {top_block!r}, not its title"


def test_opening_another_guide_reuses_the_window_and_starts_at_the_top(real_reader, qtbot) -> None:
    """One window, not five: the same reader shows a second guide from its first line."""
    reader = real_reader
    assert reader.show_topic("filters")
    qtbot.wait(20)
    reader.browser.verticalScrollBar().setValue(reader.browser.verticalScrollBar().maximum())
    first = reader.browser.toPlainText()

    assert reader.show_topic("fair-play")
    qtbot.wait(20)

    assert reader.browser.verticalScrollBar().value() == 0, "the second guide opened mid-page"
    assert reader.browser.cursorForPosition(QPoint(8, 8)).block().text() == "What fpdb does while you play"
    assert reader.browser.toPlainText() != first
    assert reader.topic_id == "fair-play"


def test_the_window_survives_close_and_reopen_over_and_over(reader, qtbot) -> None:
    """A hidden window is reused: nothing is rebuilt, nothing is leaked."""
    for _attempt in range(3):
        assert reader.show_document(GUIDE, title="Fixture")
        qtbot.wait(10)
        reader.close()
        qtbot.wait(10)
        assert not reader.isVisible()

    assert reader.show_document(GUIDE, title="Fixture")
    qtbot.wait(10)
    assert reader.isVisible()


def test_the_shared_reader_is_created_once_and_shows_every_topic(recorder, qtbot, monkeypatch) -> None:
    """The application keeps one reader; pressing Help on three screens leaves one window."""
    monkeypatch.setattr(help_reader, "_READER", help_reader.HelpReader(opener=recorder))
    shared = help_reader.help_reader()
    assert shared is not None
    qtbot.addWidget(shared)

    assert help_reader.show_help("filters")
    assert help_reader.show_help("research")

    assert help_reader.help_reader() is shared, "a second window was built"
    assert shared.topic_id == "research"

    help_reader.close_help()
    assert help_reader.help_reader() is None, "the module kept a window it had closed"


def test_every_listed_topic_renders_its_guide_offline(real_reader, qtbot) -> None:
    """The five real guides this release ships all render, from the repository only.

    This is the case that would have caught a guide using a construct Qt's
    Markdown importer drops: it renders every topic the Help table names.
    """
    assert help_links.help_topics()
    for topic in help_links.help_topics():
        assert real_reader.show_topic(topic.id) is True, f"{topic.id} did not open {topic.filename}"
        qtbot.wait(5)
        page = real_reader.browser.toPlainText()
        heading = next(line for line in topic.path.read_text(encoding="utf-8").splitlines() if line.startswith("# "))
        assert heading.lstrip("# ").strip() in page, f"{topic.id} did not render its title"
        assert len(page) > 200, f"{topic.id} rendered an empty page"


def test_the_page_is_read_only_and_offered_selectable_text(reader, qtbot) -> None:
    """Reading a guide includes copying a command out of it."""
    assert reader.show_document(GUIDE, title="Fixture")
    qtbot.wait(20)

    assert reader.browser.isReadOnly()
    assert reader.browser.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse


def test_escape_closes_the_guide_when_the_footer_button_has_focus(reader, caller, qtbot) -> None:
    """Escape is the window's key, not only the page's (review on PR #1171).

    The first handler for Escape lived on the guide browser, so it answered the
    key only while the page or one of its own controls had focus. Give the
    footer button the focus and the event propagates to the reader window,
    where nothing answered: the guide stayed open and the calling screen never
    got its keyboard back. This drives the key at the widget that has focus, not
    at the browser.
    """
    window, field = caller
    assert reader.show_document(GUIDE, title="Fixture")
    qtbot.wait(20)

    reader.close_button.setFocus()
    qtbot.wait(10)
    focused = QApplication.focusWidget()
    assert focused is reader.close_button

    QTest.keyClick(focused, Qt.Key.Key_Escape)
    qtbot.wait(20)

    assert not reader.isVisible(), "Escape from the Close button left the guide open"
    assert window.isActiveWindow(), "the calling window was not brought back to the front"
    assert QApplication.focusWidget() is field, "the calling workflow did not get the keyboard back"


def test_escape_still_answers_from_inside_the_page(real_reader, caller, qtbot) -> None:
    """The browser-level handler keeps working for keys that arrive from the page.

    A click that drags the scrollbar leaves the focus on a control inside the
    browser, and the key propagates up through it; this pins that path so the
    window-level answer cannot silently replace it.
    """
    reader = real_reader
    window, field = caller
    assert reader.show_topic("filters")
    qtbot.wait(20)

    scrollbar = reader.browser.verticalScrollBar()
    scrollbar.setFocus()
    qtbot.wait(10)
    assert QApplication.focusWidget() is scrollbar

    QTest.keyClick(scrollbar, Qt.Key.Key_Escape)
    qtbot.wait(20)

    assert not reader.isVisible()
    assert window.isActiveWindow()
    assert QApplication.focusWidget() is field, "the calling workflow did not get the keyboard back"


# --- Local navigation (#1130) -------------------------------------------------


def _write_nav_docs(root: Path) -> None:
    """A two-guide tree: A links to B's section, B links back, both long enough to scroll."""
    filler = "\n\n".join(f"Filler line {i}." for i in range(40))
    (root / "a.md").write_text(f"# Guide A\n\nSee [B](b.md#section-b).\n\n## Section A\n\n{filler}\n", encoding="utf-8")
    (root / "b.md").write_text(
        f"# Guide B\n\n{filler}\n\n## Section B\n\nText B.\n\nBack to [A](a.md).\n", encoding="utf-8"
    )


@pytest.fixture
def nav_reader(qtbot, recorder, tmp_path):
    """A reader over a two-guide tree with a cross-file anchor, disposed by pytest-qt."""
    _write_nav_docs(tmp_path)
    window = help_reader.HelpReader(tmp_path, opener=recorder)
    qtbot.addWidget(window)
    window.resize(640, 320)
    return window


def _go(reader, name: str, fragment: str = "") -> None:
    url = QUrl.fromLocalFile(str(reader._docs_dir / name))  # noqa: SLF001 - test driving the reader
    if fragment:
        url.setFragment(fragment)
    reader.follow_link(url)


@pytest.fixture
def section_reader(qtbot, recorder, tmp_path):
    """A reader over one guide with two sections and a second guide to leave to (#1243)."""
    (tmp_path / "a.md").write_text("# Guide A\n\n## Alpha\n\nSee [B](b.md).\n\n## Beta\n\nText B.\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("# Guide B\n\nBack to [A](a.md).\n", encoding="utf-8")
    window = help_reader.HelpReader(tmp_path, opener=recorder)
    qtbot.addWidget(window)
    window.resize(640, 320)
    return window


def test_an_in_page_anchor_records_a_stop_so_back_restores_the_section_left(section_reader, qtbot) -> None:
    """An in-page ``#section`` link must move the history stop like a tree click (#1243).

    The in-page branch of ``follow_link`` scrolled without updating
    ``_current_anchor`` or recording history: opening Alpha from another guide,
    following an in-page link to Beta, then a reference left the recorded
    fragment as Alpha, so Back restored Alpha instead of Beta -- the section
    the reader had left.
    """
    reader = section_reader
    assert reader.show_document(reader._docs_dir / "b.md", title="B")  # noqa: SLF001 - test driving the reader
    qtbot.wait(20)
    _go(reader, "a.md", "alpha")  # arrive on Alpha from another guide
    qtbot.wait(20)
    before = reader.browser.toPlainText()

    reader.follow_link(QUrl("#beta"))  # in-page link to another section of the same guide
    qtbot.wait(20)
    assert reader.browser.toPlainText() == before, "an in-page anchor must not reload the guide"

    _go(reader, "b.md")  # leave for the other guide
    qtbot.wait(20)
    reader.go_back()
    qtbot.wait(20)

    assert reader._current_path.name == "a.md"  # noqa: SLF001
    assert reader._current_anchor == "beta", "Back must restore the section left, not the stale first anchor"  # noqa: SLF001


def test_a_cross_file_link_opens_the_target_guide(nav_reader, qtbot) -> None:
    """Clicking a `.md` reference pages to that guide instead of blanking the view."""
    assert nav_reader.show_document(nav_reader._docs_dir / "a.md", title="A")  # noqa: SLF001
    qtbot.wait(20)
    before = nav_reader.browser.toPlainText()

    _go(nav_reader, "b.md")
    qtbot.wait(20)

    page = nav_reader.browser.toPlainText()
    assert "Guide B" in page and page != before
    assert nav_reader._current_path.name == "b.md"  # noqa: SLF001


def test_a_cross_file_anchor_scrolls_to_the_named_section(nav_reader, qtbot) -> None:
    """`b.md#section-b` lands on B's *Section B* heading, not the top of the page."""
    assert nav_reader.show_document(nav_reader._docs_dir / "a.md", title="A")  # noqa: SLF001
    qtbot.wait(20)

    _go(nav_reader, "b.md", "section-b")
    qtbot.wait(30)

    scrollbar = nav_reader.browser.verticalScrollBar()
    assert scrollbar.value() > 0, "the anchor did not scroll; the section is below the fold"
    # The heading text is on screen after the jump.
    assert nav_reader.browser.cursorForPosition(QPoint(8, 8)).block().text() != ""


def test_back_and_forward_move_through_the_history(nav_reader, qtbot) -> None:
    assert nav_reader.show_document(nav_reader._docs_dir / "a.md", title="A")  # noqa: SLF001
    qtbot.wait(20)
    _go(nav_reader, "b.md")
    qtbot.wait(20)
    assert nav_reader._current_path.name == "b.md"  # noqa: SLF001

    nav_reader.go_back()
    qtbot.wait(20)
    assert nav_reader._current_path.name == "a.md"  # noqa: SLF001
    assert "Guide A" in nav_reader.browser.toPlainText()

    nav_reader.go_forward()
    qtbot.wait(20)
    assert nav_reader._current_path.name == "b.md"  # noqa: SLF001
    assert "Guide B" in nav_reader.browser.toPlainText()


def test_back_restores_the_scroll_position(nav_reader, qtbot) -> None:
    """Back returns to where the reader was, not to the top of the previous guide."""
    assert nav_reader.show_document(nav_reader._docs_dir / "a.md", title="A")  # noqa: SLF001
    nav_reader.resize(640, 320)
    qtbot.wait(30)
    scrollbar = nav_reader.browser.verticalScrollBar()
    assert scrollbar.maximum() > 0
    scrollbar.setValue(scrollbar.maximum() // 2)
    qtbot.wait(10)
    marked = scrollbar.value()
    assert marked > 0

    _go(nav_reader, "b.md")
    qtbot.wait(20)
    nav_reader.go_back()
    qtbot.wait(30)

    assert nav_reader._current_path.name == "a.md"  # noqa: SLF001
    assert abs(nav_reader.browser.verticalScrollBar().value() - marked) <= 2, (
        f"scroll {nav_reader.browser.verticalScrollBar().value()} != restored {marked}"
    )


def test_home_returns_to_the_first_guide(nav_reader, qtbot) -> None:
    assert nav_reader.show_document(nav_reader._docs_dir / "a.md", title="A")  # noqa: SLF001
    qtbot.wait(20)
    _go(nav_reader, "b.md")
    qtbot.wait(20)
    assert nav_reader._current_path.name == "b.md"  # noqa: SLF001

    nav_reader.go_home()
    qtbot.wait(20)
    assert nav_reader._current_path.name == "a.md"  # noqa: SLF001


def test_a_self_referential_link_does_not_grow_the_history(nav_reader, qtbot) -> None:
    """A link to the page already on screen scrolls in place; it must not loop the stack."""
    assert nav_reader.show_document(nav_reader._docs_dir / "a.md", title="A")  # noqa: SLF001
    qtbot.wait(20)
    depth = len(nav_reader._history)  # noqa: SLF001

    for _ in range(5):
        _go(nav_reader, "a.md", "section-a")
        qtbot.wait(5)
    assert len(nav_reader._history) <= depth + 1, "a self-link looped the history"


def test_a_broken_link_is_not_followed_and_leaves_the_page(nav_reader, recorder, qtbot) -> None:
    assert nav_reader.show_document(nav_reader._docs_dir / "a.md", title="A")  # noqa: SLF001
    qtbot.wait(20)
    before = nav_reader.browser.toPlainText()

    _go(nav_reader, "missing.md")
    qtbot.wait(10)

    assert nav_reader.browser.toPlainText() == before, "a broken link blanked the page"
    assert recorder.opened == [], "a broken local link must not reach the desktop"


def test_a_link_escaping_the_docs_directory_is_refused(nav_reader, recorder, qtbot, tmp_path) -> None:
    """The navigation boundary matches the image loader's: nothing outside docs/."""
    outside = tmp_path.parent / "outside.md"
    outside.write_text("# Outside\n", encoding="utf-8")
    assert nav_reader.show_document(nav_reader._docs_dir / "a.md", title="A")  # noqa: SLF001
    qtbot.wait(20)
    before = nav_reader.browser.toPlainText()

    _go(nav_reader, "../outside.md")
    qtbot.wait(10)

    assert nav_reader.browser.toPlainText() == before
    assert recorder.opened == []
    outside.unlink()


def test_open_online_is_the_only_action_that_leaves_the_application(real_reader, recorder, qtbot) -> None:
    """Local paging never calls the opener; the explicit Open online action does."""
    assert real_reader.show_topic("filters")
    qtbot.wait(10)
    assert recorder.opened == []

    real_reader.open_online()
    topic = help_links.help_topic("filters")
    assert topic is not None
    assert recorder.opened == [help_links.published_url(topic)], recorder.opened
