"""Routing: ``open_help`` opens local guides in the embedded reader (#1130).

Before this slice the Help buttons handed the guide's ``file://`` URL to
``QDesktopServices``, so the guide opened in whatever external viewer the
desktop had -- or nowhere. Now a local guide opens in the application's own
reader, and the desktop opener is reserved for deliberate external navigation.
These cases drive the real entry point the screens call, with the desktop
recorder standing in for ``QDesktopServices`` so a test never opens a browser.
"""

from __future__ import annotations

import pytest
from PySide6.QtGui import QDesktopServices

from fpdb_3_legacy import help_links, help_reader

pytestmark = pytest.mark.qt


class _Recorder:
    """Stands in for the desktop, so a test never opens a real browser."""

    def __init__(self) -> None:
        self.opened: list[str] = []

    def __call__(self, url: object) -> bool:
        self.opened.append(str(url))
        return True


@pytest.fixture(autouse=True)
def _forget_the_shared_reader():
    """The module keeps one reader for the application; no test may inherit it."""
    help_reader.close_help()
    yield
    help_reader.close_help()


def test_opening_each_topic_uses_the_reader_not_the_desktop(qtbot, monkeypatch) -> None:
    """All five Help topics open in the reader; the desktop is never launched."""
    opened: list[str] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    help_reader.close_help()  # build the shared reader under the patched opener

    for topic in help_links.help_topics():
        assert help_links.open_help(topic.id) is True, topic.id
        reader = help_reader.help_reader()
        assert reader is not None and reader.isVisible(), topic.id
        assert reader.topic_id == topic.id, topic.id
        qtbot.wait(5)

    assert opened == [], f"a local guide must not launch the desktop: {opened}"


def test_the_injected_opener_is_used_for_deliberate_external_navigation_only(qtbot) -> None:
    """A fake opener sees only the explicit "Open online" action, never a local guide."""
    recorder = _Recorder()
    assert help_links.open_help("filters", opener=recorder) is True
    reader = help_reader.help_reader()
    assert reader is not None and reader.topic_id == "filters"
    qtbot.wait(5)
    assert recorder.opened == [], "displaying a local guide must not use the opener"

    reader.open_online()
    topic = help_links.help_topic("filters")
    assert topic is not None
    assert recorder.opened == [help_links.published_url(topic)], recorder.opened


def test_an_unknown_topic_returns_false_without_opening_a_window(qtbot) -> None:
    """An invalid id is a caller's mistake: no crash, no window, a logged warning."""
    assert help_links.open_help("no-such-topic") is False
    reader = help_reader.help_reader()
    assert reader is None or not reader.isVisible()


def test_a_headless_caller_still_uses_the_injected_opener(monkeypatch) -> None:
    """With no QApplication the desktop-opener contract is unchanged (#1130).

    This pins the seam the existing headless tests rely on: remove the running
    application and ``open_help`` falls back to the injectable opener with the
    guide's URL, exactly as before routing existed.
    """
    from PySide6.QtWidgets import QApplication

    monkeypatch.setattr(QApplication, "instance", staticmethod(lambda: None))
    opened: list[str] = []
    topic = help_links.help_topic("filters")
    assert topic is not None
    assert help_links.open_help("filters", opener=lambda url: opened.append(url) or True) is True
    assert opened == [topic.url()], opened
