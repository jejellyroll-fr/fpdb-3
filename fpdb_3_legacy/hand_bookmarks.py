"""Persistent hand bookmarks (favorite hands), their tags and review status.

Qt-free repository over the ``HandBookmarks``, ``HandTags`` and
``HandBookmarkTags`` tables (#973, #974). It only ever writes those tables: a
bookmark never touches a hand, a statistic or a HUD cache row.

Every write commits on success and rolls back on failure, and marking is
idempotent: marking a hand twice leaves one bookmark.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any

from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("db")

REVIEW_UNREVIEWED = "unreviewed"
REVIEW_REVIEWED = "reviewed"
REVIEW_STATUSES = (REVIEW_UNREVIEWED, REVIEW_REVIEWED)
SOURCE_MANUAL = "manual"
MAX_TAG_NAME = 64

_COLOR_LEN = 7
_IN_CHUNK = 500

_HAND_IDENTITY = (
    "SELECT h.id, g.siteId, h.siteHandNo FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId) WHERE h.id = %s"
)
_SELECT_BOOKMARKS = (
    "SELECT id, handId, siteId, siteHandNo, note, reviewStatus, source, createdTs, updatedTs FROM HandBookmarks"
)


class BookmarkError(ValueError):
    """The request names something a bookmark cannot be (bad status, tag, hand)."""


@dataclass(frozen=True)
class HandBookmark:
    """One bookmarked hand."""

    id: int
    hand_id: int
    site_id: int
    site_hand_no: str
    note: str
    review_status: str
    source: str
    created: Any
    updated: Any
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class HandTag:
    """A user-defined tag."""

    id: int
    name: str
    color: str | None
    description: str | None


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
    return display, unicodedata.normalize("NFKC", display).casefold()


def _valid_hand_id(hand_id: Any) -> int:
    if isinstance(hand_id, bool) or not isinstance(hand_id, int) or hand_id <= 0:
        raise BookmarkError(f"Not a stored hand id: {hand_id!r}")
    return hand_id


def _valid_status(status: str) -> str:
    if status not in REVIEW_STATUSES:
        raise BookmarkError(f"Unknown review status: {status!r}")
    return status


class HandBookmarkRepository:
    """Store, remove and query bookmarks through a :class:`Database`."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self._ph = db.sql.query["placeholder"]

    # -- plumbing ---------------------------------------------------------

    def _q(self, statement: str) -> str:
        return statement.replace("%s", self._ph)

    def _run(self, statement: str, params: tuple = ()) -> Any:
        cursor = self.db.get_cursor()
        cursor.execute(self._q(statement), params)
        return cursor

    def _in(self, ids: list[Any]) -> tuple[str, list[Any]]:
        return ",".join([self._ph] * len(ids)), list(ids)

    def _transaction(self, work: Any) -> Any:
        try:
            result = work()
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return result

    # -- bookmarks --------------------------------------------------------

    def mark(self, hand_id: int, *, source: str = SOURCE_MANUAL) -> HandBookmark:
        """Bookmark ``hand_id``; an already marked hand keeps its annotations."""
        hand_id = _valid_hand_id(hand_id)

        def work() -> None:
            existing = self._run("SELECT id FROM HandBookmarks WHERE handId = %s", (hand_id,)).fetchone()
            if existing:
                return
            identity = self._run(_HAND_IDENTITY, (hand_id,)).fetchone()
            if identity is None:
                raise BookmarkError(f"No stored hand has id {hand_id}")
            self._run(
                "INSERT INTO HandBookmarks (handId, siteId, siteHandNo, note, reviewStatus, source)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (hand_id, int(identity[1]), str(identity[2]), "", REVIEW_UNREVIEWED, source),
            )

        try:
            self._transaction(work)
        except BookmarkError:
            raise
        except Exception:
            # A concurrent writer may have marked the same hand first: the unique
            # handId then refuses ours, and the bookmark is there all the same.
            if not self.is_marked(hand_id):
                raise
        bookmark = self.get(hand_id)
        if bookmark is None:  # pragma: no cover - the transaction above just stored it
            raise BookmarkError(f"Hand {hand_id} could not be bookmarked")
        return bookmark

    def unmark(self, hand_id: int) -> bool:
        """Remove the bookmark of ``hand_id`` with its note and tag links.

        The tags themselves stay. Returns whether a bookmark was removed.
        """
        hand_id = _valid_hand_id(hand_id)

        def work() -> bool:
            row = self._run("SELECT id FROM HandBookmarks WHERE handId = %s", (hand_id,)).fetchone()
            if row is None:
                return False
            self._run("DELETE FROM HandBookmarkTags WHERE bookmarkId = %s", (int(row[0]),))
            self._run("DELETE FROM HandBookmarks WHERE id = %s", (int(row[0]),))
            return True

        return bool(self._transaction(work))

    def toggle(self, hand_id: int) -> bool:
        """Flip the bookmark of ``hand_id``; returns True when it is now marked."""
        if self.is_marked(hand_id):
            self.unmark(hand_id)
            return False
        self.mark(hand_id)
        return True

    def is_marked(self, hand_id: int) -> bool:
        hand_id = _valid_hand_id(hand_id)
        return self._run("SELECT 1 FROM HandBookmarks WHERE handId = %s", (hand_id,)).fetchone() is not None

    def marked_among(self, hand_ids: list[int]) -> set[int]:
        """The ids of ``hand_ids`` that are bookmarked, in one query per chunk."""
        marked: set[int] = set()
        ids = [_valid_hand_id(i) for i in hand_ids]
        for start in range(0, len(ids), _IN_CHUNK):
            marks, params = self._in(ids[start : start + _IN_CHUNK])
            cursor = self.db.get_cursor()
            cursor.execute(
                "SELECT handId FROM HandBookmarks WHERE handId IN (<marks>)".replace("<marks>", marks), params
            )
            marked.update(int(row[0]) for row in cursor.fetchall())
        return marked

    def get(self, hand_id: int) -> HandBookmark | None:
        hand_id = _valid_hand_id(hand_id)
        row = self._run(_SELECT_BOOKMARKS + " WHERE handId = %s", (hand_id,)).fetchone()
        if row is None:
            return None
        return self._build(row, self._tags_of([int(row[0])]))

    def list_marked(self, *, review_status: str | None = None) -> list[HandBookmark]:
        """Every bookmark, oldest first, with its tags, optionally by review status."""
        statement = _SELECT_BOOKMARKS
        params: tuple = ()
        if review_status is not None:
            statement += " WHERE reviewStatus = %s"
            params = (_valid_status(review_status),)
        rows = self._run(statement + " ORDER BY id", params).fetchall()
        tags = self._tags_of([int(r[0]) for r in rows])
        return [self._build(r, tags) for r in rows]

    def marked_hand_ids(self, *, review_status: str | None = None) -> list[int]:
        """The bookmarked hand ids, for a filter applied before pagination."""
        return [b.hand_id for b in self.list_marked(review_status=review_status)]

    def _tags_of(self, bookmark_ids: list[int]) -> dict[int, tuple[str, ...]]:
        found: dict[int, list[str]] = {}
        for start in range(0, len(bookmark_ids), _IN_CHUNK):
            marks, params = self._in(bookmark_ids[start : start + _IN_CHUNK])
            cursor = self.db.get_cursor()
            cursor.execute(
                (
                    "SELECT bt.bookmarkId, t.name FROM HandBookmarkTags bt"
                    " INNER JOIN HandTags t ON (t.id = bt.tagId)"
                    " WHERE bt.bookmarkId IN (<marks>) ORDER BY t.nameKey"
                ).replace("<marks>", marks),
                params,
            )
            for bookmark_id, name in cursor.fetchall():
                found.setdefault(int(bookmark_id), []).append(str(name))
        return {k: tuple(v) for k, v in found.items()}

    @staticmethod
    def _build(row: Any, tags: dict[int, tuple[str, ...]]) -> HandBookmark:
        return HandBookmark(
            id=int(row[0]),
            hand_id=int(row[1]),
            site_id=int(row[2]),
            site_hand_no=str(row[3]),
            note=str(row[4] or ""),
            review_status=str(row[5]),
            source=str(row[6]),
            created=row[7],
            updated=row[8],
            tags=tags.get(int(row[0]), ()),
        )

    def _bookmark_id(self, hand_id: int) -> int:
        row = self._run("SELECT id FROM HandBookmarks WHERE handId = %s", (_valid_hand_id(hand_id),)).fetchone()
        if row is None:
            raise BookmarkError(f"Hand {hand_id} is not bookmarked")
        return int(row[0])

    def set_note(self, hand_id: int, note: str) -> None:
        def work() -> None:
            bookmark_id = self._bookmark_id(hand_id)
            self._run(
                "UPDATE HandBookmarks SET note = %s, updatedTs = CURRENT_TIMESTAMP WHERE id = %s",
                (note or "", bookmark_id),
            )

        self._transaction(work)

    def set_review_status(self, hand_id: int, status: str) -> None:
        status = _valid_status(status)

        def work() -> None:
            bookmark_id = self._bookmark_id(hand_id)
            self._run(
                "UPDATE HandBookmarks SET reviewStatus = %s, updatedTs = CURRENT_TIMESTAMP WHERE id = %s",
                (status, bookmark_id),
            )

        self._transaction(work)

    # -- tags -------------------------------------------------------------

    def create_tag(self, name: str, color: str | None = None, description: str | None = None) -> HandTag:
        """Create a tag, or return the existing one whose normalized name matches."""
        display, key = normalize_tag_name(name)
        if color is not None and not (len(color) == _COLOR_LEN and color.startswith("#")):
            raise BookmarkError(f"Not a #rrggbb color: {color!r}")

        def work() -> None:
            if self._run("SELECT id FROM HandTags WHERE nameKey = %s", (key,)).fetchone():
                return
            self._run(
                "INSERT INTO HandTags (name, nameKey, color, description) VALUES (%s, %s, %s, %s)",
                (display, key, color, description),
            )

        try:
            self._transaction(work)
        except Exception:
            if self._tag_row(key) is None:
                raise
        tag = self._tag_row(key)
        if tag is None:  # pragma: no cover - the transaction above just stored it
            raise BookmarkError(f"Tag {display!r} could not be created")
        return tag

    def _tag_row(self, key: str) -> HandTag | None:
        row = self._run("SELECT id, name, color, description FROM HandTags WHERE nameKey = %s", (key,)).fetchone()
        return None if row is None else HandTag(int(row[0]), str(row[1]), row[2], row[3])

    def list_tags(self) -> list[HandTag]:
        rows = self._run("SELECT id, name, color, description FROM HandTags ORDER BY nameKey").fetchall()
        return [HandTag(int(r[0]), str(r[1]), r[2], r[3]) for r in rows]

    def rename_tag(self, old_name: str, new_name: str) -> HandTag:
        """Rename a tag in place, so every assignment follows it."""
        _, old_key = normalize_tag_name(old_name)
        display, new_key = normalize_tag_name(new_name)

        def work() -> None:
            current = self._tag_row(old_key)
            if current is None:
                raise BookmarkError(f"No tag named {old_name!r}")
            clash = self._tag_row(new_key)
            if clash is not None and clash.id != current.id:
                raise BookmarkError(f"A tag named {new_name!r} already exists")
            self._run(
                "UPDATE HandTags SET name = %s, nameKey = %s WHERE id = %s",
                (display, new_key, current.id),
            )

        self._transaction(work)
        renamed = self._tag_row(new_key)
        if renamed is None:  # pragma: no cover - the transaction above just stored it
            raise BookmarkError(f"Tag {new_name!r} could not be renamed")
        return renamed

    def delete_tag(self, name: str) -> bool:
        """Delete a tag and its assignments; bookmarks and notes stay."""
        _, key = normalize_tag_name(name)

        def work() -> bool:
            tag = self._tag_row(key)
            if tag is None:
                return False
            self._run("DELETE FROM HandBookmarkTags WHERE tagId = %s", (tag.id,))
            self._run("DELETE FROM HandTags WHERE id = %s", (tag.id,))
            return True

        return bool(self._transaction(work))

    def assign_tag(self, hand_id: int, name: str) -> None:
        """Give the bookmark of ``hand_id`` a tag, creating the tag if new."""
        tag = self.create_tag(name)

        def work() -> None:
            bookmark_id = self._bookmark_id(hand_id)
            link = (bookmark_id, tag.id)
            if self._run("SELECT 1 FROM HandBookmarkTags WHERE bookmarkId = %s AND tagId = %s", link).fetchone():
                return
            self._run("INSERT INTO HandBookmarkTags (bookmarkId, tagId) VALUES (%s, %s)", link)

        self._transaction(work)

    def unassign_tag(self, hand_id: int, name: str) -> None:
        _, key = normalize_tag_name(name)

        def work() -> None:
            bookmark_id = self._bookmark_id(hand_id)
            tag = self._tag_row(key)
            if tag is not None:
                self._run("DELETE FROM HandBookmarkTags WHERE bookmarkId = %s AND tagId = %s", (bookmark_id, tag.id))

        self._transaction(work)

    # -- reconciliation ---------------------------------------------------

    def find_orphans(self) -> list[HandBookmark]:
        """Bookmarks whose hand is no longer stored (deleted or rebuilt).

        Reported, never relinked: the room identity is on the bookmark for a
        person or a restore step to decide with.
        """
        rows = self._run(
            _SELECT_BOOKMARKS
            + " WHERE NOT EXISTS (SELECT 1 FROM Hands h WHERE h.id = HandBookmarks.handId) ORDER BY id",
        ).fetchall()
        tags = self._tags_of([int(r[0]) for r in rows])
        return [self._build(r, tags) for r in rows]
