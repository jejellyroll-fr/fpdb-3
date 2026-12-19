"""Build the guide navigation tree from the registry and the documents (#1132).

Qt-free on purpose: the tree is computed from the topic registry
(:mod:`fpdb_3_legacy.help_topics`) and the Markdown documents themselves, so it
is testable without a desktop and the reader only has to render it. Nothing here
duplicates the list of guides in Qt -- the registry is the one source, so a future
screen that adds a topic (the #951/#983/#1013 epics) appears here by editing the
registry alone.

The slug and link rules mirror what ``tools/check_docs_links.py`` validates
(#1129), so an anchor the tree shows is an anchor the reader's section scrolling
reaches. ``installed`` is decided by file existence: the reader reads from
``DOCS_DIR`` today, and wiring ``help_manifest.BundleResolver`` in for packaged
builds is the follow-up tracked in #1224.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from fpdb_3_legacy import help_topics

#: Markdown suffixes a guide reference may name.
_MARKDOWN_SUFFIXES: Final[frozenset[str]] = frozenset({".md", ".markdown"})

# --- Markdown scanning rules, mirroring tools/check_docs_links.py (#1129) ---
_HEADING = re.compile(r"^ {0,3}(?P<hashes>#{1,6})\s+(?P<text>.*?)\s*#*\s*$", re.MULTILINE)
_INLINE = re.compile(r"!?\[(?P<text>[^\]]*)\]\((?P<target><[^>]*>|[^)\s]+)(?:\s+\"[^\"]*\")?\)")
_DEFINITION = re.compile(r"^ {0,3}\[(?P<id>[^\]]+)\]:\s*(?P<target><[^>]*>|\S+)", re.MULTILINE)
_FENCE = re.compile(r"^(?P<fence>```+|~~~+).*?^(?P=fence)\s*$", re.MULTILINE | re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]+`")


def slugify(heading: str) -> str:
    """The anchor a Markdown reader generates for one heading.

    The GitHub rule the guides are written against (#1129): lowercase, drop
    everything that is not a letter, a digit, a space, a hyphen or an underscore,
    then turn spaces into hyphens. Accented letters are kept, so a heading in
    French still has a reachable anchor. This is the single slug rule the tree
    and the reader's section scrolling share.
    """
    text = heading.strip().lower()
    kept: list[str] = []
    for character in text:
        category = unicodedata.category(character)
        if character in " -_" or category[0] in ("L", "N", "M"):
            kept.append(character)
        elif character.isspace():
            kept.append(" ")
    return "".join(kept).strip().replace(" ", "-")


@dataclass(frozen=True)
class Section:
    """One heading in a guide: the tree leaf a click scrolls to."""

    title: str
    anchor: str
    level: int


@dataclass(frozen=True)
class Guide:
    """One document in the tree: a user guide or an advanced reference.

    ``landing`` is ``True`` for the five user guides the registry lists and
    ``False`` for an advanced reference reached through them, which is what lets
    the tree distinguish the two. ``installed`` is decided by file existence.
    """

    topic_id: str
    title: str
    path: Path
    installed: bool
    landing: bool
    sections: tuple[Section, ...]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _strip_fences(text: str) -> str:
    """Blank fenced code blocks, keeping line count, so examples are not read."""
    return _FENCE.sub(lambda match: "\n" * match.group(0).count("\n"), text)


def _strip_code(text: str) -> str:
    """Blank fenced and inline code, so a link written as an example is not followed."""
    return _strip_fences(_INLINE_CODE.sub("", text))


def sections_of(path: Path) -> tuple[Section, ...]:
    """Every heading of one document, anchors numbered like GitHub for duplicates.

    Inline code keeps its text in a heading's anchor (a heading may show the
    syntax of a stat), matching the rule #1129 validates. A missing file has no
    sections, which is how an uninstalled guide shows no content.
    """
    if not path.is_file():
        return ()
    text = _strip_fences(_read(path))
    seen: dict[str, int] = {}
    sections: list[Section] = []
    for match in _HEADING.finditer(text):
        title = match.group("text").strip()
        base = slugify(title)
        if base in seen:
            seen[base] += 1
            anchor = f"{base}-{seen[base]}"
        else:
            seen[base] = 0
            anchor = base
        sections.append(Section(title=title, anchor=anchor, level=len(match.group("hashes"))))
    return tuple(sections)


def section_bodies(path: Path) -> tuple[tuple[Section, str], ...]:
    """Each section of *path* paired with its markdown body (#1133 search).

    Headings are the ones :func:`sections_of` lists -- the same regex, and any
    heading inside a fenced code block is skipped, so an example never opens a
    section; a test pins the two lists to agree on every shipped guide. Bodies
    keep the original markdown text between one heading line and the next;
    text before the first heading is not indexed.
    """
    if not path.is_file():
        return ()
    text = _read(path)
    fences = [match.span() for match in _FENCE.finditer(text)]
    headings = [
        match for match in _HEADING.finditer(text) if not any(start <= match.start() < end for start, end in fences)
    ]
    seen: dict[str, int] = {}
    sections: list[tuple[Section, str]] = []
    for index, match in enumerate(headings):
        title = match.group("text").strip()
        base = slugify(title)
        if base in seen:
            seen[base] += 1
            anchor = f"{base}-{seen[base]}"
        else:
            seen[base] = 0
            anchor = base
        line_end = text.find("\n", match.start())
        body_start = len(text) if line_end == -1 else line_end + 1
        body_end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        section = Section(title=title, anchor=anchor, level=len(match.group("hashes")))
        sections.append((section, text[body_start:body_end]))
    return tuple(sections)


def title_of(path: Path) -> str:
    """A document's display title: its first level-1 heading, else its file stem."""
    if path.is_file():
        for match in _HEADING.finditer(_strip_fences(_read(path))):
            if len(match.group("hashes")) == 1:
                return match.group("text").strip()
    return path.stem


def references_of(path: Path) -> Iterator[Path]:
    """Local Markdown files one document links to, resolved against it.

    Remote URLs, same-page anchors, images and non-Markdown targets are skipped:
    the tree only navigates to guides. Code (fenced or inline) is blanked first,
    so a link shown as an example is never followed.
    """
    if not path.is_file():
        return
    text = _strip_code(_read(path))
    targets: list[str] = [match.group("target").strip("<>") for match in _INLINE.finditer(text)]
    for match in _DEFINITION.finditer(text):
        target = match.group("target").strip("<>")
        if target and ("/" in target or "." in target or target.startswith("#")):
            targets.append(target)
    for target in targets:
        if target.startswith("#") or "://" in target or target.lower().startswith("mailto:"):
            continue
        file_part = target.split("#", 1)[0]
        if not file_part or Path(file_part).suffix.lower() not in _MARKDOWN_SUFFIXES:
            continue
        try:
            yield (path.parent / file_part).resolve()
        except (OSError, RuntimeError):
            continue


def user_guides(docs_dir: Path, topics: Iterable[help_topics.HelpTopic]) -> tuple[Guide, ...]:
    """The registry's user guides, in registry order, each with its sections.

    A guide whose file is absent is still listed (so the tree shows the catalog
    is incomplete) but marked ``installed=False`` and carrying no sections.
    """
    guides: list[Guide] = []
    for topic in topics:
        path = docs_dir / topic.filename
        installed = path.is_file()
        guides.append(
            Guide(
                topic_id=topic.id,
                title=topic.title,
                path=path,
                installed=installed,
                landing=True,
                sections=sections_of(path) if installed else (),
            )
        )
    return tuple(guides)


def advanced_references(docs_dir: Path, topics: Iterable[help_topics.HelpTopic]) -> tuple[Guide, ...]:
    """Developer references reachable from the user guides through local links.

    A breadth-first walk from the registry's guides, following only local
    Markdown links that stay inside ``docs_dir``. The registry's own guides are
    excluded, so the result is exactly the advanced material the tree shows
    under its Reference group, distinct from the user guides. Order is first-
    reached, which is stable for a given set of documents.
    """
    root = docs_dir.resolve()
    registry = {(docs_dir / topic.filename).resolve() for topic in topics}
    seen: set[Path] = set(registry)
    queue: list[Path] = [path for path in registry if path.is_file()]
    references: list[Guide] = []
    while queue:
        current = queue.pop(0)
        for target in references_of(current):
            try:
                resolved = target.resolve()
            except (OSError, RuntimeError):
                continue
            if not resolved.is_relative_to(root) or resolved in seen or not resolved.is_file():
                continue
            seen.add(resolved)
            queue.append(resolved)
            references.append(
                Guide(
                    topic_id="",
                    title=title_of(resolved),
                    path=resolved,
                    installed=True,
                    landing=False,
                    sections=sections_of(resolved),
                )
            )
    return tuple(references)


__all__ = [
    "Guide",
    "Section",
    "advanced_references",
    "sections_of",
    "slugify",
    "title_of",
    "user_guides",
]
