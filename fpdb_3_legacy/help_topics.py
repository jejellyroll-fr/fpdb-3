"""Which guide belongs to which screen, as pure data (#334).

The user guides live in ``docs/`` and the technical references beside them. This
module is the one place that says which guide belongs to which screen, so the
Help affordances cannot drift from the docs they name, and a test can check that
every topic resolves to a file that exists.

It is deliberately free of Qt and of the reader: the table is importable by a
parser, a tool or a test with no application running, and both the routing in
``help_links`` and the window in ``help_reader`` read it from here, which keeps
those two from importing each other.

Only the *user* guides are opened from the UI. The developer references
(``query-engine.md``, ``dynamic-panels.md``, ...) stay linked from the guides
themselves, so a reader is never dropped into engine vocabulary.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

#: The repository's docs directory, resolved from this file (``fpdb_3_legacy/``).
DOCS_DIR: Final[Path] = Path(__file__).resolve().parent.parent / "docs"

#: Where the same guides are published, for a build that has no docs directory.
#:
#: The installers ship the application modules, not the repository's
#: documentation, so ``DOCS_DIR`` points at a directory that is not there. A
#: missing file used to be logged and answered ``False``, which turns the Help
#: button into a no-op in exactly the build a new user would open first; the
#: guide is opened as published instead.
DOCS_URL: Final[str] = "https://github.com/jejellyroll-fr/fpdb-3/blob/development/docs"


@dataclass(frozen=True)
class HelpTopic:
    """One screen's guide: a stable id, a title and the file it opens."""

    id: str
    title: str
    filename: str

    @property
    def path(self) -> Path:
        return DOCS_DIR / self.filename

    def exists(self) -> bool:
        return self.path.is_file()

    def url(self) -> str:
        """The URL a desktop handler opens: the local guide, else the published one."""
        if self.path.is_file():
            return self.path.as_uri()
        return published_url(self)


#: The screens that offer help, in the order the guides introduce them.
#:
#: A topic is listed only once its guide is in the tree: an entry pointing at a
#: document nobody wrote turns the Help button into a log line, which is the
#: failure mode this table exists to catch -- and so does a screen that asks for
#: a topic nobody listed, which is how the Dynamic HUD button reached this table
#: with nothing behind it. The id is what the button calls; the filename is the
#: *user* guide, never a developer reference beside it.
TOPICS: Final[tuple[HelpTopic, ...]] = (
    HelpTopic("filters", "Filters", "filters.md"),
    HelpTopic("research", "Research Browser", "research-quick-start.md"),
    HelpTopic("research-omaha", "Research Browser for Omaha", "research-omaha.md"),
    HelpTopic("hud-dynamic", "Dynamic HUD panels", "hud-dynamic-guide.md"),
    HelpTopic("hud-stats", "HUD Stats Guide", "hud-stats-guide.md"),
    HelpTopic("fair-play", "What fpdb does while you play", "fair-play.md"),
)

_BY_ID: Final[dict[str, HelpTopic]] = {topic.id: topic for topic in TOPICS}


def published_url(topic: HelpTopic) -> str:
    """Where *topic*'s guide is published, whatever this build carries (#1127).

    The reader offers it on the page it shows for a guide the installation does
    not have, so it needs the address of the published guide without asking
    whether a local copy exists -- which is exactly what :meth:`HelpTopic.url`
    answers.
    """
    return f"{DOCS_URL}/{topic.filename}"


def help_topic(topic_id: str) -> HelpTopic | None:
    """The topic an id names, or ``None`` when nothing offers help there."""
    return _BY_ID.get(str(topic_id or "").strip())


def help_topics() -> tuple[HelpTopic, ...]:
    """Every screen that offers help, for a test or an index page."""
    return TOPICS


__all__ = [
    "DOCS_DIR",
    "DOCS_URL",
    "HelpTopic",
    "TOPICS",
    "help_topic",
    "help_topics",
    "published_url",
]
