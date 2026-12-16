"""What a hand-review annotation is made of, shared by its repository and its archive.

The tag vocabulary of #1082 and the values a tag may carry live here rather than
in :mod:`fpdb_3_legacy.hand_bookmarks` so that the repository and
:mod:`fpdb_3_legacy.hand_bookmark_archive` can both reach them without importing
each other. The archive is a layer above the repository -- it reads and writes
tags and bookmark annotations through it -- and the repository in turn offers
:meth:`HandBookmarkRepository.export_archive` to callers, so neither module can
own this vocabulary alone without the two forming a cycle.

Nothing here touches a database: these are the plain definitions both layers
agree on. The catalogue the application offers, and every statement that stores
a tag, stay in the repository.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Final

REVIEW_UNREVIEWED = "unreviewed"
REVIEW_REVIEWED = "reviewed"
REVIEW_STATUSES = (REVIEW_UNREVIEWED, REVIEW_REVIEWED)
MAX_TAG_NAME = 64
BOOKMARK_ARCHIVE_FORMAT = "fpdb-hand-bookmarks"
#: The archive layout this project reads and writes (#1082 raised it to 2).
BOOKMARK_ARCHIVE_VERSION = 2
#: Every archive layout that can be imported: 1 holds no catalogue metadata.
BOOKMARK_ARCHIVE_VERSIONS: Final = (1, 2)

#: A tag definition belongs either to the user or to the catalogue the app offers.
TAG_ORIGIN_USER = "user"
TAG_ORIGIN_PRESET = "preset"
TAG_ORIGINS = (TAG_ORIGIN_USER, TAG_ORIGIN_PRESET)

#: The icon a tag is drawn with when it has none, or names an unknown one.
TAG_ICON_GENERIC = "tag"
#: The bounded set of semantic icon ids (#1082). A key is not a glyph: the renderer
#: draws it, so no emoji font and no system glyph is involved, and a key that is
#: not here falls back to :data:`TAG_ICON_GENERIC` instead of rendering nothing.
TAG_ICON_KEYS: Final = frozenset(
    {
        TAG_ICON_GENERIC,
        "circle-question",
        "warning",
        "thumbs-up",
        "book-open",
        "lightning",
        "speech-bubble",
    }
)
MAX_TAG_ICON_KEY = 32
MAX_TAG_PRESET_KEY = 48
MAX_TAG_SORT_ORDER = 1_000_000

_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


class BookmarkError(ValueError):
    """The request names something a bookmark cannot be (bad status, tag, hand)."""


@dataclass(frozen=True)
class HandTag:  # pylint: disable=too-many-instance-attributes  # a tag's identity, look and provenance
    """A tag of the catalogue, whoever owns its definition.

    The last six fields are the catalogue metadata of #1082. Their defaults are
    what a tag written before the catalogue existed reads as: the person's own,
    no preset identity, no icon (the generic one), no position, not pinned, not
    hidden.
    """

    id: int
    name: str
    color: str | None
    description: str | None
    icon_key: str | None = None
    preset_key: str | None = None
    origin: str = TAG_ORIGIN_USER
    sort_order: int = 0
    pinned: bool = False
    hidden: bool = False

    @property
    def is_preset(self) -> bool:
        """Whether the catalogue offered this tag, rather than the person writing it."""
        return self.origin == TAG_ORIGIN_PRESET

    @property
    def icon(self) -> str:
        """The icon key to draw: the tag's own when it is known, the generic one otherwise."""
        return self.icon_key if self.icon_key in TAG_ICON_KEYS else TAG_ICON_GENERIC


@dataclass(frozen=True)
class BookmarkRestoreResult:
    """The outcome of an annotation restore; unresolved records remain in the archive."""

    imported: int
    unchanged: int
    unresolved: tuple[dict[str, Any], ...]
    conflicts: tuple[dict[str, Any], ...]


def normalize_tag_name(name: str) -> tuple[str, str]:
    """Return ``(display name, comparison key)`` for a tag name.

    The display name is trimmed with inner whitespace collapsed; the key is its
    NFKC casefold, so "Bluff", "bluff" and "BLUFF " are one tag.
    """
    if not isinstance(name, str):
        raise BookmarkError("A tag name must be text")
    display = " ".join(name.split())
    if not display:
        raise BookmarkError("A tag name cannot be empty")
    if len(display) > MAX_TAG_NAME:
        raise BookmarkError(f"A tag name is at most {MAX_TAG_NAME} characters")
    key = unicodedata.normalize("NFKC", display).casefold()
    if len(key) > MAX_TAG_NAME:
        # Folding can lengthen a name ("ß" becomes "ss"); the key column is no wider than the name's.
        raise BookmarkError(f"A tag name is at most {MAX_TAG_NAME} characters once case-folded")
    return display, key


def validate_tag_color(color: Any) -> str | None:
    """Return ``color`` after checking it is ``#rrggbb``, or None for no accent (#1082).

    Six hexadecimal digits, nothing else: the length and prefix check this
    replaces accepted ``#zzzzzz`` and ``#12345g``, which neither a stylesheet nor
    a painter can use.
    """
    if color is None:
        return None
    if not isinstance(color, str) or _HEX_COLOR.fullmatch(color) is None:
        raise BookmarkError(f"Not a #rrggbb color: {color!r}")
    return color


def validate_tag_icon(icon_key: Any) -> str | None:
    """Return ``icon_key`` after checking it names a bounded icon, or None for the generic one.

    An empty string means "no icon of its own", like None. Anything else has to be
    one of :data:`TAG_ICON_KEYS`: the set is what the renderer can draw, so a key
    invented by a caller would reach a widget with nothing to draw.
    """
    if icon_key is None:
        return None
    if not isinstance(icon_key, str):
        raise BookmarkError(f"Not a tag icon: {icon_key!r}")
    key = icon_key.strip()
    if not key:
        return None
    if len(key) > MAX_TAG_ICON_KEY or key not in TAG_ICON_KEYS:
        raise BookmarkError(f"Not a known tag icon: {icon_key!r}")
    return key
