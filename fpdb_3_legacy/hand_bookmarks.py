"""Persistent hand bookmarks (favorite hands), their tags and review status.

Qt-free repository over the ``HandBookmarks``, ``HandTags`` and
``HandBookmarkTags`` tables (#973, #974). It only ever writes those tables: a
bookmark never touches a hand, a statistic or a HUD cache row.

Every write commits on success and rolls back on failure, and marking is
idempotent: marking a hand twice leaves one bookmark.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.sql_queries_bookmarks import bookmark_queries

log = get_logger("db")

REVIEW_UNREVIEWED = "unreviewed"
REVIEW_REVIEWED = "reviewed"
REVIEW_STATUSES = (REVIEW_UNREVIEWED, REVIEW_REVIEWED)
SOURCE_MANUAL = "manual"
MAX_TAG_NAME = 64
BOOKMARK_ARCHIVE_FORMAT = "fpdb-hand-bookmarks"
BOOKMARK_ARCHIVE_VERSION = 1

_COLOR_LEN = 7


class BookmarkError(ValueError):
    """The request names something a bookmark cannot be (bad status, tag, hand)."""


@dataclass(frozen=True)
class HandBookmark:  # pylint: disable=too-many-instance-attributes  # a record of facts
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
        placeholder = db.sql.query["placeholder"]
        self._sql = {name: text.replace("%s", placeholder) for name, text in bookmark_queries().items()}

    # -- plumbing ---------------------------------------------------------

    def _run(self, name: str, params: tuple = ()) -> Any:
        cursor = self.db.get_cursor()
        cursor.execute(self._sql[name], params)  # nosemgrep: statements are the constants of sql_queries_bookmarks
        return cursor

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
        """Bookmark ``hand_id``; an already marked hand keeps its annotations.

        Refused when an orphaned bookmark still holds the id (a hand deleted and
        its id reused): discard it with :meth:`discard_orphan` first.
        """
        hand_id = _valid_hand_id(hand_id)

        def work() -> None:
            if self._run("bookmark_find_live_id", (hand_id,)).fetchone():
                return
            if self._run("bookmark_find_any_id", (hand_id,)).fetchone():
                raise BookmarkError(f"An orphaned bookmark of another hand holds id {hand_id}")
            identity = self._run("bookmark_hand_identity", (hand_id,)).fetchone()
            if identity is None:
                raise BookmarkError(f"No stored hand has id {hand_id}")
            self._run(
                "bookmark_insert",
                (hand_id, int(identity[1]), int(identity[2]), "", REVIEW_UNREVIEWED, source),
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

        This deletes annotations and asks nothing: a surface reaches it through
        :class:`fpdb_3_legacy.hand_review_actions.HandReviewService`, which states
        what the removal costs before it gets here (#1081).
        """
        hand_id = _valid_hand_id(hand_id)

        def work() -> bool:
            row = self._run("bookmark_find_live_id", (hand_id,)).fetchone()
            if row is None:
                return False
            self._run("bookmark_delete_links", (int(row[0]),))
            self._run("bookmark_delete", (int(row[0]),))
            return True

        return bool(self._transaction(work))

    def is_marked(self, hand_id: int) -> bool:
        return self._run("bookmark_find_live_id", (_valid_hand_id(hand_id),)).fetchone() is not None

    def marked_among(self, hand_ids: list[int]) -> set[int]:
        """The ids of ``hand_ids`` that are bookmarked, in one query.

        Bookmarks are few, so the span of the ids is read and intersected here.
        """
        ids = {_valid_hand_id(i) for i in hand_ids}
        if not ids:
            return set()
        rows = self._run("bookmark_marked_in_range", (min(ids), max(ids))).fetchall()
        return {int(r[0]) for r in rows} & ids

    def get(self, hand_id: int) -> HandBookmark | None:
        row = self._run("bookmark_select_one", (_valid_hand_id(hand_id),)).fetchone()
        if row is None:
            return None
        names = tuple(str(r[0]) for r in self._run("bookmark_tags_of_one", (int(row[0]),)).fetchall())
        return self._build(row, {int(row[0]): names})

    def list_marked(self, *, review_status: str | None = None) -> list[HandBookmark]:
        """Every live bookmark, oldest first, with its tags, optionally by review status."""
        if review_status is None:
            rows = self._run("bookmark_select_live").fetchall()
        else:
            rows = self._run("bookmark_select_live_by_status", (_valid_status(review_status),)).fetchall()
        tags = self._all_tags()
        return [self._build(r, tags) for r in rows]

    def marked_hand_ids(self, *, review_status: str | None = None) -> list[int]:
        """The bookmarked hand ids, for a filter applied before pagination."""
        return [b.hand_id for b in self.list_marked(review_status=review_status)]

    def _all_tags(self) -> dict[int, tuple[str, ...]]:
        found: dict[int, list[str]] = {}
        for bookmark_id, name in self._run("bookmark_tags_of_all").fetchall():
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
        row = self._run("bookmark_find_live_id", (_valid_hand_id(hand_id),)).fetchone()
        if row is None:
            raise BookmarkError(f"Hand {hand_id} is not bookmarked")
        return int(row[0])

    def set_note(self, hand_id: int, note: str) -> None:
        def work() -> None:
            self._run("bookmark_set_note", (note or "", self._bookmark_id(hand_id)))

        self._transaction(work)

    def set_review_status(self, hand_id: int, status: str) -> None:
        status = _valid_status(status)

        def work() -> None:
            self._run("bookmark_set_status", (status, self._bookmark_id(hand_id)))

        self._transaction(work)

    def set_note_and_status(self, hand_id: int, note: str, status: str) -> None:
        """Write the note and the review status together, or write neither (#1081).

        The review pane saves both in one action. Two statements in two transactions
        left the note stored as reviewed without the status whenever the second one
        failed, which reads as a review the user never gave.
        """
        status = _valid_status(status)

        def work() -> None:
            self._run("bookmark_set_note_and_status", (note or "", status, self._bookmark_id(hand_id)))

        self._transaction(work)

    # -- tags -------------------------------------------------------------

    def create_tag(self, name: str, color: str | None = None, description: str | None = None) -> HandTag:
        """Create a tag, or return the existing one whose normalized name matches."""
        display, key = normalize_tag_name(name)
        if color is not None and not (len(color) == _COLOR_LEN and color.startswith("#")):
            raise BookmarkError(f"Not a #rrggbb color: {color!r}")

        def work() -> None:
            if self._run("tag_find_by_key", (key,)).fetchone():
                return
            self._run("tag_insert", (display, key, color, description))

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
        row = self._run("tag_find_by_key", (key,)).fetchone()
        return None if row is None else HandTag(int(row[0]), str(row[1]), row[2], row[3])

    def list_tags(self) -> list[HandTag]:
        return [HandTag(int(r[0]), str(r[1]), r[2], r[3]) for r in self._run("tag_list").fetchall()]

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
            self._run("tag_rename", (display, new_key, current.id))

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
            self._run("tag_delete_links", (tag.id,))
            self._run("tag_delete", (tag.id,))
            return True

        return bool(self._transaction(work))

    def assign_tag(self, hand_id: int, name: str) -> None:
        """Give the bookmark of ``hand_id`` a tag, creating the tag if new."""
        tag = self.create_tag(name)

        def work() -> None:
            link = (self._bookmark_id(hand_id), tag.id)
            if self._run("tag_link_exists", link).fetchone():
                return
            self._run("tag_link_insert", link)

        self._transaction(work)

    def set_tags(self, hand_id: int, names: Collection[str]) -> None:
        """Give the bookmark of ``hand_id`` exactly these tags, all or nothing.

        Unknown tags are created. Every name is checked before anything is written, and
        the changes share one transaction, so a failure leaves the tags as they were.
        """
        by_key = {key: display for display, key in (normalize_tag_name(n) for n in names)}

        def work() -> None:
            bookmark_id = self._bookmark_id(hand_id)
            keep: set[int] = set()
            for key, display in by_key.items():
                row = self._run("tag_find_by_key", (key,)).fetchone()
                if row is None:
                    self._run("tag_insert", (display, key, None, None))
                    row = self._run("tag_find_by_key", (key,)).fetchone()
                keep.add(int(row[0]))
            current = {int(r[0]) for r in self._run("bookmark_tag_ids_of_one", (bookmark_id,)).fetchall()}
            for tag_id in sorted(keep - current):
                self._run("tag_link_insert", (bookmark_id, tag_id))
            for tag_id in sorted(current - keep):
                self._run("tag_link_delete", (bookmark_id, tag_id))

        self._transaction(work)

    def unassign_tag(self, hand_id: int, name: str) -> None:
        _, key = normalize_tag_name(name)

        def work() -> None:
            bookmark_id = self._bookmark_id(hand_id)
            tag = self._tag_row(key)
            if tag is not None:
                self._run("tag_link_delete", (bookmark_id, tag.id))

        self._transaction(work)

    # -- reconciliation ---------------------------------------------------

    def find_orphans(self) -> list[HandBookmark]:
        """Bookmarks whose hand is gone or whose id now holds another hand.

        Reported, never relinked: the room identity is on the bookmark for a
        person or a restore step to decide with.
        """
        rows = self._run("bookmark_select_orphans").fetchall()
        tags = self._all_tags()
        return [self._build(r, tags) for r in rows]

    def discard_orphan(self, bookmark_id: int) -> bool:
        """Delete an orphaned bookmark by its own id; a live one is left alone."""

        def work() -> bool:
            if self._run("bookmark_is_orphan", (int(bookmark_id),)).fetchone() is None:
                return False
            self._run("bookmark_delete_links", (int(bookmark_id),))
            self._run("bookmark_delete", (int(bookmark_id),))
            return True

        return bool(self._transaction(work))

    # -- local archive ----------------------------------------------------

    def export_archive(self) -> dict[str, Any]:
        """Return a versioned portable archive of local annotations."""
        from fpdb_3_legacy.hand_bookmark_archive import export_archive

        return export_archive(self)

    def restore_archive(self, archive: Any) -> BookmarkRestoreResult:
        """Restore exact room identities without guessing or overwriting conflicts."""
        from fpdb_3_legacy.hand_bookmark_archive import restore_archive

        return restore_archive(self, archive)
