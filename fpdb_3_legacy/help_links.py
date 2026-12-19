"""Open a screen's guide, in the embedded reader or the desktop (#334, #1130).

The topic table -- which guide belongs to which screen -- lives in
``help_topics`` and is re-exported here so existing ``help_links.X`` callers
(``help_manifest``, the build tool, the tests) keep working unchanged. This
module adds only the *opening* half: :func:`open_help`, the one entry point
every Help button calls.

Splitting the data (``help_topics``) from the routing (here) is what lets
``help_reader`` read the table without importing this module back; the two
used to import each other, which the linters flag as a cycle.
"""

from __future__ import annotations

from typing import Any

from . import stat_glossary
from .help_topics import (
    DOCS_DIR,
    DOCS_URL,
    TOPICS,
    HelpTopic,
    help_topic,
    help_topics,
    published_url,
)
from .loggingFpdb import get_logger

log = get_logger("help_links")

__all__ = [
    "DOCS_DIR",
    "DOCS_URL",
    "HelpTopic",
    "TOPICS",
    "help_topic",
    "help_topics",
    "open_help",
    "open_stat_help",
    "published_url",
]


def open_help(topic_id: str, *, anchor: str = "", opener: Any = None) -> bool:
    """Open a topic's guide, returning whether anything was opened.

    An unknown topic is logged and answered ``False`` rather than raising: a Help
    button that cannot find its document must not take the window down with it.

    Since #1130 a guide this build carries opens in the embedded reader when a
    Qt application is running -- the desktop's viewer (``QDesktopServices``) is
    *not* launched for a local guide. The desktop opener is reserved for
    deliberate external navigation (the reader's "Open online" action and
    external links) and for callers with no Qt application, where no reader can
    be shown. ``opener`` keeps its string-URL contract and stays injectable so
    the behaviour can be tested without a desktop.

    ``anchor`` is the section of the guide to scroll to in the reader (#1137);
    a caller with no Qt application cannot scroll anything, so it is ignored
    on the desktop path.
    """
    topic = help_topic(topic_id)
    if topic is None:
        log.warning("No guide is installed for help topic %r", topic_id)
        return False
    shown = _show_in_reader(topic_id, anchor=anchor, opener=opener)
    if shown is not None:
        return shown
    if not topic.exists():
        log.info("Help topic %r is not in this build; opening the published guide", topic_id)
    open_url = opener if opener is not None else _desktop_opener()
    if open_url is None:
        log.info("Help for %s: %s", topic_id, topic.path)
        return False
    try:
        return bool(open_url(topic.url()))
    except Exception:  # intentional broad catch: Help must never raise into the UI
        log.exception("Could not open the guide for help topic %r", topic_id)
        return False


def open_stat_help(identifier: object, *, opener: Any = None) -> stat_glossary.Lookup:
    """Open the glossary page of the stat *identifier* names (#1137).

    The one entry point for the contextual stat links of the HUD and the
    reports. A resolved identifier opens the HUD Stats Guide in the reader,
    scrolled to the stat's section; an ambiguous or unknown one opens nothing
    and is answered as the lookup made it, so the caller can show
    :func:`stat_glossary.explain` instead of failing silently. Asking for
    documentation reads no configuration and no database.
    """
    result = stat_glossary.lookup(identifier)
    if result.kind == stat_glossary.RESOLVED:
        open_help(stat_glossary.GLOSSARY_TOPIC, anchor=result.anchor, opener=opener)
    else:
        log.info("No glossary page for stat identifier %r (%s)", identifier, result.kind)
    return result


def _show_in_reader(topic_id: str, *, anchor: str = "", opener: Any = None) -> bool | None:
    """Show *topic_id* in the embedded reader, or ``None`` when no Qt app runs.

    ``None`` tells :func:`open_help` to fall back to the desktop opener: a
    headless tool or test has no window to show a guide in and keeps the
    desktop behaviour it always had. When a ``QApplication`` exists the reader
    shows the guide (or its readable "not installed" page) and its answer is
    returned. ``opener`` keeps its string-URL contract and is adapted to the
    reader's ``QUrl`` opener, which the reader uses for external navigation
    only -- never to display a local guide. ``anchor`` is the section of the
    guide to scroll to, passed through to the reader.
    """
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:  # noqa: BLE001 - no Qt means no reader to show
        return None
    if QApplication.instance() is None:
        return None
    from fpdb_3_legacy import help_reader

    reader_opener = None
    if opener is not None:

        def _adapted(url: Any) -> bool:
            return bool(opener(url.toString()))

        reader_opener = _adapted
    return help_reader.show_help(topic_id, anchor=anchor, opener=reader_opener)


def _desktop_opener() -> Any:
    """A Qt URL opener, or ``None`` outside a Qt application."""
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
    except Exception:  # noqa: BLE001 - no Qt means no window to help
        return None

    def open_url(url: str) -> bool:
        return bool(QDesktopServices.openUrl(QUrl(url)))

    return open_url
