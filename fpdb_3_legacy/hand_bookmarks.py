"""Persistent hand bookmarks (favorite hands), their tags and review status.

Qt-free repository over the ``HandBookmarks``, ``HandTags`` and
``HandBookmarkTags`` tables (#973, #974). It only ever writes those tables: a
bookmark never touches a hand, a statistic or a HUD cache row.

Every write commits on success and rolls back on failure, and marking is
idempotent: marking a hand twice leaves one bookmark.

Tags are the person's own vocabulary (#1082). They are never a verdict: nothing
here reads a result, an EV difference or a solver, and a hand with no tag -- a
favorite among them -- is a complete annotation. A tag has a stable id, an
optional semantic ``icon_key``, an optional accent colour, a position in the
catalogue, an optional pin, and an ownership scope: ``'preset'`` for the
catalogue the application offers (:data:`DEFAULT_TAG_PRESETS`) and ``'user'``
for everything a person writes. A preset's identity is its ``preset_key``, never
its displayed name, so the same preset can be called whatever a translation
makes of it without disturbing a single saved filter.

The default catalogue is *offered*, never imposed: :meth:`ensure_default_tag_presets`
creates the presets that are absent, keeps the metadata of a preset that already
exists, never resurrects one that was hidden or removed, and refuses to take over
a name a person's own tag already holds -- :meth:`adopt_preset`, :meth:`rename_tag`
and doing nothing are the three explicit answers it leaves to them.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, Final

# REVIEW_REVIEWED is re-exported rather than used here: the panes and the tests
# have always taken this status from this module, and the vocabulary itself now
# lives in hand_annotation_model. Ruff still reports a name that nothing reads.
from fpdb_3_legacy.hand_annotation_metadata import HandAnnotations
from fpdb_3_legacy.hand_annotation_model import (  # noqa: F401  # pylint: disable=unused-import
    MAX_TAG_SORT_ORDER,
    REVIEW_REVIEWED,
    REVIEW_STATUSES,
    REVIEW_UNREVIEWED,
    TAG_ORIGIN_PRESET,
    TAG_ORIGIN_USER,
    BookmarkError,
    BookmarkRestoreResult,
    HandTag,
    normalize_tag_name,
    validate_tag_color,
    validate_tag_icon,
)
from fpdb_3_legacy.i18n import N_, gettext
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.sql_queries_bookmarks import bookmark_queries

log = get_logger("db")

SOURCE_MANUAL = "manual"
#: The gap between two catalogue positions, so one tag can move between two others.
TAG_ORDER_STEP = 10
#: How many hands one :meth:`HandBookmarkRepository.tags_for_hand_ids` batch reads.
TAG_BATCH = 200


@dataclass(frozen=True)
class TagPreset:
    """One tag of the catalogue the application offers (#1082).

    ``key`` is the stable identity: it is what a saved filter, an archive and a
    migration recognise, and it is never translated or displayed. ``name`` is the
    display name a database gets when the preset is created -- a snapshot of the
    language in use at that moment, which the person may then rename freely.
    """

    key: str
    name: str
    icon_key: str
    color: str
    sort_order: int


#: The default catalogue (#1082). These are manual labels a person puts on their
#: own hands; none of them asserts that a decision was right or wrong, and losing
#: a hand is never by itself a ``mistake``.
DEFAULT_TAG_PRESETS: Final = (
    TagPreset("questionable", N_("Questionable"), "circle-question", "#d97706", 10),
    TagPreset("mistake", N_("Mistake"), "warning", "#dc2626", 20),
    TagPreset("well_played", N_("Well played"), "thumbs-up", "#16a34a", 30),
    TagPreset("study", N_("Study"), "book-open", "#2563eb", 40),
    TagPreset("bluff", N_("Bluff"), "lightning", "#7c3aed", 50),
    TagPreset("discuss", N_("Discuss"), "speech-bubble", "#0891b2", 60),
)
_PRESETS_BY_KEY: Final = {preset.key: preset for preset in DEFAULT_TAG_PRESETS}


class _Unchanged:
    """The marker of an argument :meth:`HandBookmarkRepository.set_tag_metadata` leaves alone."""

    def __repr__(self) -> str:  # pragma: no cover - a debugging aid
        return "<unchanged>"


_UNCHANGED = _Unchanged()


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
class TagPresetCollision:
    """A default preset the catalogue did not create, because a tag already holds its name."""

    preset_key: str
    default_name: str
    tag: HandTag


@dataclass(frozen=True)
class TagCatalogInit:
    """What one :meth:`HandBookmarkRepository.ensure_default_tag_presets` pass did."""

    #: The preset keys this pass created.
    created: tuple[str, ...] = ()
    #: The preset keys that were already in the catalogue, renamed or not, hidden or not.
    present: tuple[str, ...] = ()
    #: The presets left out because a tag already holds their default name.
    collisions: tuple[TagPresetCollision, ...] = ()


@dataclass(frozen=True)
class TagCatalogReset:
    """What one explicit :meth:`HandBookmarkRepository.reset_tag_presets` did."""

    #: The preset keys that were missing and are now in the catalogue.
    created: tuple[str, ...] = ()
    #: The preset keys that were hidden and are visible again.
    restored: tuple[str, ...] = ()
    #: The presets still left out, because a tag holds their default name.
    collisions: tuple[TagPresetCollision, ...] = ()


def _valid_sort_order(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_TAG_SORT_ORDER:
        raise BookmarkError(f"Not a tag position: {value!r}")
    return value


def _valid_flag(value: Any, what: str) -> bool:
    if not isinstance(value, bool):
        raise BookmarkError(f"Not a {what} flag: {value!r}")
    return value


def _tag_metadata_updates(
    *,
    color: str | None | _Unchanged,
    description: str | None | _Unchanged,
    icon_key: str | None | _Unchanged,
    pinned: bool | _Unchanged,
    hidden: bool | _Unchanged,
    sort_order: int | _Unchanged,
) -> dict[str, Any]:
    """Validate the arguments of :meth:`HandBookmarkRepository.set_tag_metadata` that were passed.

    A field left at ``_UNCHANGED`` is absent from the result, so the caller rewrites
    nothing it was not asked to; a field passed as None is present and clears the
    column. Everything is checked before any statement runs.
    """
    updates: dict[str, Any] = {}
    if not isinstance(color, _Unchanged):
        updates["color"] = validate_tag_color(color)
    if not isinstance(description, _Unchanged):
        if description is not None and not isinstance(description, str):
            raise BookmarkError(f"Not a tag description: {description!r}")
        updates["description"] = description
    if not isinstance(icon_key, _Unchanged):
        updates["iconKey"] = validate_tag_icon(icon_key)
    if not isinstance(pinned, _Unchanged):
        updates["pinned"] = _valid_flag(pinned, "pinned")
    if not isinstance(hidden, _Unchanged):
        updates["hidden"] = _valid_flag(hidden, "hidden")
    if not isinstance(sort_order, _Unchanged):
        updates["sortOrder"] = _valid_sort_order(sort_order)
    return updates


def _tag_from_row(row: Any) -> HandTag:
    """Build a tag from one row of the shared column list of ``sql_queries_bookmarks``."""
    return HandTag(
        id=int(row[0]),
        name=str(row[1]),
        color=None if row[2] is None else str(row[2]),
        description=None if row[3] is None else str(row[3]),
        icon_key=None if row[4] is None else str(row[4]),
        preset_key=None if row[5] is None else str(row[5]),
        origin=str(row[6] or TAG_ORIGIN_USER),
        sort_order=int(row[7] or 0),
        pinned=bool(row[8]),
        hidden=bool(row[9]),
    )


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
        sql = self._sql[name]
        if "<ids>" in sql:
            if not params:
                raise BookmarkError("An exact-id query needs at least one id")
            placeholder = self.db.sql.query["placeholder"]
            sql = sql.replace("<ids>", ", ".join([placeholder] * len(params)))
        cursor.execute(sql, params)  # nosemgrep: statements are the constants of sql_queries_bookmarks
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

    def append_note_if_unchanged(self, hand_id: int, expected: str | None, finding: str) -> None:
        """Append a confirmed finding, preserving existing status and tags."""
        hand_id = _valid_hand_id(hand_id)

        def work() -> None:
            row = self._run("bookmark_select_one", (hand_id,)).fetchone()
            if row is None:
                if expected is not None or self._run("bookmark_find_any_id", (hand_id,)).fetchone():
                    raise BookmarkError("The bookmark changed. Review the finding again.")
                identity = self._run("bookmark_hand_identity", (hand_id,)).fetchone()
                if identity is None:
                    raise BookmarkError("The hand is no longer available.")
                self._run("bookmark_insert", (hand_id, int(identity[1]), int(identity[2]), "", REVIEW_UNREVIEWED, SOURCE_MANUAL))
                bookmark_id = self._bookmark_id(hand_id)
                previous = ""
            else:
                previous = str(row[4] or "")
                if expected is None or previous != expected:
                    raise BookmarkError("The bookmark changed. Review the finding again.")
                bookmark_id = int(row[0])
            note = previous + ("\n\n" if previous else "") + finding
            cursor = self._run("bookmark_set_note_if_unchanged", (note, bookmark_id, previous))
            if cursor.rowcount != 1:
                raise BookmarkError("The bookmark changed. Review the finding again.")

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

    def create_tag(
        self,
        name: str,
        color: str | None = None,
        description: str | None = None,
        *,
        icon_key: str | None = None,
    ) -> HandTag:
        """Create a user tag, or return the existing one whose normalized name matches.

        A name the catalogue hides is refused rather than handed back: a hidden
        preset is a tag the person removed, and a picker that silently reused it
        would show nothing for the assignment (#1082).
        """
        display, key = normalize_tag_name(name)
        color = validate_tag_color(color)
        icon_key = validate_tag_icon(icon_key)
        existing = self._tag_row(key)
        if existing is not None:
            return self._usable_tag(existing)

        def work() -> None:
            self._run(
                "tag_insert", (display, key, color, description, TAG_ORIGIN_USER, None, icon_key, 0, False, False)
            )

        try:
            self._transaction(work)
        except Exception:
            if self._tag_row(key) is None:
                raise
        tag = self._tag_row(key)
        if tag is None:  # pragma: no cover - the transaction above just stored it
            raise BookmarkError(f"Tag {display!r} could not be created")
        return self._usable_tag(tag)

    @staticmethod
    def _usable_tag(tag: HandTag) -> HandTag:
        """Return ``tag``, refusing one the catalogue hides (#1082)."""
        if tag.hidden:
            raise BookmarkError(
                f"The default tag {tag.name!r} was removed; restore it from the tag catalogue or choose another name"
            )
        return tag

    def _tag_row(self, key: str) -> HandTag | None:
        """The tag whose normalized name is ``key``, hidden ones included."""
        row = self._run("tag_find_by_key", (key,)).fetchone()
        return None if row is None else _tag_from_row(row)

    def _tag_row_by_preset(self, preset_key: str) -> HandTag | None:
        row = self._run("tag_find_by_preset", (preset_key,)).fetchone()
        return None if row is None else _tag_from_row(row)

    def tag_by_id(self, tag_id: int) -> HandTag | None:
        """The tag with this id, hidden ones included, for a surface resolving saved ids."""
        if isinstance(tag_id, bool) or not isinstance(tag_id, int) or tag_id <= 0:
            raise BookmarkError(f"Not a stored tag id: {tag_id!r}")
        row = self._run("tag_find_by_id", (tag_id,)).fetchone()
        return None if row is None else _tag_from_row(row)

    def list_tags(self, *, include_hidden: bool = False) -> list[HandTag]:
        """The catalogue in display order: by position, then by name.

        Hidden tags are the presets a person removed; they are left out by default
        and kept available for a caller that has to reason about saved ids
        (``include_hidden=True``), never for a picker.
        """
        tags = [_tag_from_row(row) for row in self._run("tag_list").fetchall()]
        return tags if include_hidden else [tag for tag in tags if not tag.hidden]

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
        """Delete a tag and its assignments; bookmarks and notes stay.

        A preset is hidden instead of erased (#1082). Its id is what a saved filter
        names, and the catalogue must not hand that id -- or that default tag -- back
        to anything else, so the row stays with its key and name reserved and out of
        every picker. :meth:`reset_tag_presets` is how a person brings one back.
        """
        _, key = normalize_tag_name(name)

        def work() -> bool:
            tag = self._tag_row(key)
            if tag is None or tag.hidden:
                return False
            self._run("tag_delete_links", (tag.id,))
            if tag.is_preset:
                self._run(
                    "tag_set_metadata",
                    (tag.color, tag.description, tag.icon_key, tag.sort_order, tag.pinned, True, tag.id),
                )
            else:
                self._run("tag_delete", (tag.id,))
            return True

        return bool(self._transaction(work))

    def set_tag_metadata(
        self,
        name: str,
        *,
        color: str | None | _Unchanged = _UNCHANGED,
        description: str | None | _Unchanged = _UNCHANGED,
        icon_key: str | None | _Unchanged = _UNCHANGED,
        pinned: bool | _Unchanged = _UNCHANGED,
        hidden: bool | _Unchanged = _UNCHANGED,
        sort_order: int | _Unchanged = _UNCHANGED,
    ) -> HandTag:
        """Change what a tag looks like without touching its id or its assignments.

        Only the arguments passed change; ``color=None`` and ``icon_key=None``
        clear one, which is how a tag goes back to no accent or to the generic
        icon. Re-colouring, re-iconing, re-pinning or re-ordering a tag leaves
        every assignment and every saved filter naming the same id (#1082).

        Hiding is the exception, because it is a removal and not a look: the
        assignments go with it, in the same transaction, so no bookmark is tagged
        with a tag no picker shows. That is the invariant the annotation archive
        relies on: a saved record never names a tag this database has removed
        (#1082).

        The ownership scope and the preset identity are not editable here: those
        are :meth:`adopt_preset` and nothing else, because recognising somebody's
        tag as a preset is a decision, not a style change.
        """
        _, key = normalize_tag_name(name)
        updates = _tag_metadata_updates(
            color=color,
            description=description,
            icon_key=icon_key,
            pinned=pinned,
            hidden=hidden,
            sort_order=sort_order,
        )

        def work() -> None:
            current = self._tag_row(key)
            if current is None:
                raise BookmarkError(f"No tag named {name!r}")
            merged: dict[str, Any] = {
                "color": current.color,
                "description": current.description,
                "iconKey": current.icon_key,
                "pinned": current.pinned,
                "hidden": current.hidden,
                "sortOrder": current.sort_order,
            }
            merged.update(updates)
            self._run(
                "tag_set_metadata",
                (
                    merged["color"],
                    merged["description"],
                    merged["iconKey"],
                    merged["sortOrder"],
                    merged["pinned"],
                    merged["hidden"],
                    current.id,
                ),
            )
            if merged["hidden"]:
                self._run("tag_delete_links", (current.id,))

        self._transaction(work)
        updated = self._tag_row(key)
        if updated is None:  # pragma: no cover - the transaction above just stored it
            raise BookmarkError(f"Tag {name!r} could not be updated")
        return updated

    def reorder_tags(self, tag_ids: Sequence[int]) -> list[HandTag]:
        """Put ``tag_ids`` first, in that order, and return the renumbered catalogue.

        The listed tags take the first positions and the rest follow in the order
        they already had, so reordering a filtered view never scatters the
        catalogue. Every position is rewritten to a multiple of
        :data:`TAG_ORDER_STEP` -- the whole catalogue is renumbered, because
        leaving two tags on one position would leave their order to the name
        fallback and quietly ignore what was asked. Rows already at their target
        position are not written again.
        """
        ordered: list[int] = []
        for tag_id in tag_ids:
            if isinstance(tag_id, bool) or not isinstance(tag_id, int) or tag_id <= 0:
                raise BookmarkError(f"Not a stored tag id: {tag_id!r}")
            if tag_id in ordered:
                raise BookmarkError(f"Tag id {tag_id} is listed twice")
            ordered.append(tag_id)
        current = self.list_tags(include_hidden=True)
        known = {tag.id: tag for tag in current}
        unknown = [tag_id for tag_id in ordered if tag_id not in known]
        if unknown:
            raise BookmarkError(f"No tag has id {unknown[0]}")
        target = ordered + [tag.id for tag in current if tag.id not in ordered]

        def work() -> None:
            for index, tag_id in enumerate(target, start=1):
                position = index * TAG_ORDER_STEP
                if known[tag_id].sort_order != position:
                    self._run("tag_set_sort_order", (position, tag_id))

        self._transaction(work)
        return self.list_tags()

    # -- the default catalogue --------------------------------------------

    def _preset_keys(self) -> set[str]:
        """The preset keys the catalogue holds, hidden presets included."""
        return {str(row[0]) for row in self._run("tag_preset_keys").fetchall()}

    def ensure_default_tag_presets(self) -> TagCatalogInit:
        """Offer :data:`DEFAULT_TAG_PRESETS`, creating only the presets that are absent.

        Idempotent by construction, and non-destructive by policy (#1082):

        * a preset that exists -- renamed, recoloured, re-iconed, hidden -- is left
          exactly as it is, so a person's edits survive every connection;
        * a hidden or hidden-and-removed preset is never brought back; only
          :meth:`reset_tag_presets` does that, on request;
        * a default name that a person's own tag already holds is *not* taken over:
          the tag is reported as a collision and nothing is created, because
          adopting it, renaming it or leaving it alone are the person's calls.

        Runs on every connection, so the first query is the whole fast path.
        """
        present = self._preset_keys()
        if all(preset.key in present for preset in DEFAULT_TAG_PRESETS):
            return TagCatalogInit(present=tuple(preset.key for preset in DEFAULT_TAG_PRESETS))
        created: list[str] = []
        collisions: list[TagPresetCollision] = []

        def work() -> None:
            for preset in DEFAULT_TAG_PRESETS:
                if preset.key in present:
                    continue
                if self._create_preset(preset, collisions):
                    created.append(preset.key)

        self._transaction(work)
        return TagCatalogInit(
            created=tuple(created),
            present=tuple(preset.key for preset in DEFAULT_TAG_PRESETS if preset.key in present),
            collisions=tuple(collisions),
        )

    def _create_preset(self, preset: TagPreset, collisions: list[TagPresetCollision]) -> bool:
        """Create ``preset`` unless a tag holds its default name; True when it was created."""
        display, name_key = normalize_tag_name(gettext(preset.name))
        held = self._tag_row(name_key)
        if held is not None:
            collisions.append(TagPresetCollision(preset.key, display, held))
            return False
        self._run(
            "tag_insert",
            (
                display,
                name_key,
                preset.color,
                None,
                TAG_ORIGIN_PRESET,
                preset.key,
                preset.icon_key,
                preset.sort_order,
                False,
                False,
            ),
        )
        return True

    def reset_tag_presets(self) -> TagCatalogReset:
        """Restore the default catalogue on request, and only on request.

        The presets that were hidden become visible again with the metadata they
        had, the missing ones are created, and nothing else changes: a renamed
        preset keeps its name, its colour, its icon and its position, and a
        person's own tag is neither adopted nor overwritten. A default name still
        held by such a tag stays a collision, reported for :meth:`adopt_preset`.
        """
        created: list[str] = []
        restored: list[str] = []
        collisions: list[TagPresetCollision] = []

        def work() -> None:
            for preset in DEFAULT_TAG_PRESETS:
                current = self._tag_row_by_preset(preset.key)
                if current is None:
                    if self._create_preset(preset, collisions):
                        created.append(preset.key)
                    continue
                if current.hidden:
                    self._run(
                        "tag_set_metadata",
                        (
                            current.color,
                            current.description,
                            current.icon_key,
                            current.sort_order,
                            current.pinned,
                            False,
                            current.id,
                        ),
                    )
                    restored.append(preset.key)

        self._transaction(work)
        return TagCatalogReset(created=tuple(created), restored=tuple(restored), collisions=tuple(collisions))

    def adopt_preset(self, preset_key: str, name: str) -> HandTag:
        """Recognise an existing tag as default preset ``preset_key``, keeping its metadata.

        The answer to a collision: the person's tag keeps its name spelling, its
        colour and its description, and gains the preset identity, the default
        position and the default icon when it has none. Nothing is overwritten and
        no assignment moves, because the tag keeps its id.
        """
        preset = _PRESETS_BY_KEY.get(preset_key)
        if preset is None:
            raise BookmarkError(f"Not a default tag: {preset_key!r}")
        current = self._tag_row_by_preset(preset_key)
        if current is not None:
            raise BookmarkError(f"The default tag {preset_key!r} is already in the catalogue")
        _, key = normalize_tag_name(name)
        _, default_key = normalize_tag_name(gettext(preset.name))
        if key != default_key:
            raise BookmarkError(f"{name!r} is not the default name of the tag {preset_key!r}")
        existing = self._tag_row(key)
        if existing is None:
            raise BookmarkError(f"No tag named {name!r}")
        if existing.is_preset:
            raise BookmarkError(f"{name!r} already belongs to another default tag")

        def work() -> None:
            self._run(
                "tag_adopt_preset",
                (TAG_ORIGIN_PRESET, preset.key, existing.icon_key or preset.icon_key, preset.sort_order, existing.id),
            )

        self._transaction(work)
        adopted = self._tag_row_by_preset(preset.key)
        if adopted is None:  # pragma: no cover - the transaction above just stored it
            raise BookmarkError(f"Tag {name!r} could not adopt the preset {preset_key!r}")
        return adopted

    # -- assignments ------------------------------------------------------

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
            keep = self._ensure_tag_ids(by_key)
            current = {int(r[0]) for r in self._run("bookmark_tag_ids_of_one", (bookmark_id,)).fetchall()}
            for tag_id in sorted(keep - current):
                self._run("tag_link_insert", (bookmark_id, tag_id))
            for tag_id in sorted(current - keep):
                self._run("tag_link_delete", (bookmark_id, tag_id))

        self._transaction(work)

    def set_tag_ids(self, hand_id: int, tag_ids: Collection[int]) -> None:
        """Give the bookmark of ``hand_id`` exactly these tags, named by id, all or nothing.

        A picker that already holds the catalogue names tags by id, so applying a
        mixed selection never guesses a name and never touches a tag the person did
        not toggle (#1083). Ids that name no tag are refused before anything is
        written; a hidden tag may be unassigned but not assigned.
        """
        wanted = set()
        for tag_id in tag_ids:
            if isinstance(tag_id, bool) or not isinstance(tag_id, int) or tag_id <= 0:
                raise BookmarkError(f"Not a stored tag id: {tag_id!r}")
            wanted.add(tag_id)

        def work() -> None:
            bookmark_id = self._bookmark_id(hand_id)
            for tag_id in sorted(wanted):
                tag = self.tag_by_id(tag_id)
                if tag is None:
                    raise BookmarkError(f"No tag has id {tag_id}")
                if tag.hidden:
                    raise BookmarkError(f"The tag {tag.name!r} was removed; restore it before assigning it")
            current = {int(r[0]) for r in self._run("bookmark_tag_ids_of_one", (bookmark_id,)).fetchall()}
            for tag_id in sorted(wanted - current):
                self._run("tag_link_insert", (bookmark_id, tag_id))
            for tag_id in sorted(current - wanted):
                self._run("tag_link_delete", (bookmark_id, tag_id))

        self._transaction(work)

    def _ensure_tag_ids(self, by_key: dict[str, str]) -> set[int]:
        """The ids of the tags named by ``by_key``, creating the user tags that are absent."""
        ids: set[int] = set()
        for key, display in by_key.items():
            row = self._run("tag_find_by_key", (key,)).fetchone()
            if row is None:
                self._run("tag_insert", (display, key, None, None, TAG_ORIGIN_USER, None, None, 0, False, False))
                row = self._run("tag_find_by_key", (key,)).fetchone()
            if row is None:  # pragma: no cover - the insert above just stored it
                raise BookmarkError(f"Tag {display!r} could not be stored")
            ids.add(self._usable_tag(_tag_from_row(row)).id)
        return ids

    def unassign_tag(self, hand_id: int, name: str) -> None:
        _, key = normalize_tag_name(name)

        def work() -> None:
            bookmark_id = self._bookmark_id(hand_id)
            tag = self._tag_row(key)
            if tag is not None:
                self._run("tag_link_delete", (bookmark_id, tag.id))

        self._transaction(work)

    # -- reading a page of annotations ------------------------------------

    def annotations_for_hand_ids(self, hand_ids: Collection[int]) -> dict[int, HandAnnotations]:
        """The annotations of every bookmarked hand of ``hand_ids``, in one statement.

        A page of the Hand Viewer needs a favorite mark, the tags a hand carries,
        whether it holds a note and its review state (#976). Reading those per row
        would be one query per hand and one more while painting; this reads the
        bookmark and tag rows of the exact ids together, so a page costs one
        statement whatever number of rows it holds.

        A hand that is not bookmarked has no entry at all, and a bookmarked hand
        holding nothing maps to an instance with no tags, no note and the
        unreviewed state: "not a favorite" and "a favorite holding nothing" stay
        two different answers (#1083). The note is never read -- only whether one
        is there -- so a surface that shows presence cannot leak the text.
        """
        wanted = {_valid_hand_id(hand_id) for hand_id in hand_ids}
        if not wanted:
            return {}
        hand_ids = tuple(sorted(wanted))
        rows = self._run("bookmark_annotations_for_ids", hand_ids).fetchall()
        found: dict[int, tuple[int, bool, str, list[HandTag]]] = {}
        for row in rows:
            bookmark_id, hand_id = int(row[0]), int(row[1])
            if hand_id not in wanted:
                continue
            if hand_id not in found:
                found[hand_id] = (bookmark_id, bool(int(row[2] or 0)), str(row[3]), [])
            if row[4] is not None:
                found[hand_id][3].append(_tag_from_row(row[4:]))
        return {
            hand_id: HandAnnotations(
                hand_id=hand_id,
                tags=tuple(tags),
                has_note=has_note,
                review_status=status,
            )
            for hand_id, (_bookmark_id, has_note, status, tags) in found.items()
        }

    def _tags_of_bookmark_ids(self, bookmark_ids: Collection[int]) -> dict[int, tuple[HandTag, ...]]:
        """The tags of exactly these bookmark ids, read in one statement."""
        ids = tuple(sorted({int(bookmark_id) for bookmark_id in bookmark_ids}))
        if not ids:
            return {}
        rows = self._run("tag_rows_of_bookmark_ids", ids).fetchall()
        by_bookmark: dict[int, list[HandTag]] = {}
        for row in rows:
            by_bookmark.setdefault(int(row[0]), []).append(_tag_from_row(row[1:]))
        wanted = set(ids)
        return {bookmark_id: tuple(tags) for bookmark_id, tags in by_bookmark.items() if bookmark_id in wanted}

    def tags_for_hand_ids(
        self,
        hand_ids: Collection[int],
        *,
        batch: int = TAG_BATCH,
    ) -> dict[int, tuple[HandTag, ...]]:
        """The tags of every bookmarked hand of ``hand_ids``, read in bounded batches.

        Two statements per batch -- the live bookmarks of the requested ids, then
        the tag rows of the bookmark ids just found -- so a list of hands costs a
        handful of queries whatever its length, and a surface can render a page
        without one query per row and without reading anything at paint time (#1083).

        A bookmarked hand with no tags maps to an empty tuple; a hand that is not
        bookmarked has no entry at all, which is what a picker needs to tell "no
        tags" from "not a favorite".
        """
        wanted = {_valid_hand_id(hand_id) for hand_id in hand_ids}
        if not wanted:
            return {}
        if isinstance(batch, bool) or not isinstance(batch, int) or batch <= 0:
            raise BookmarkError(f"Not a batch size: {batch!r}")
        ordered = sorted(wanted)
        found: dict[int, tuple[HandTag, ...]] = {}
        for start in range(0, len(ordered), batch):
            chunk = ordered[start : start + batch]
            found.update(self._tags_for_hand_ids(chunk))
        return {hand_id: found[hand_id] for hand_id in ordered if hand_id in found}

    def _tags_for_hand_ids(self, hand_ids: Collection[int]) -> dict[int, tuple[HandTag, ...]]:
        """The tags of the bookmarked hands among these exact ids, in two statements."""
        ids = tuple(sorted({int(hand_id) for hand_id in hand_ids}))
        if not ids:
            return {}
        bookmarks = {
            int(row[1]): int(row[0]) for row in self._run("bookmark_ids_for_hand_ids", ids).fetchall()
        }
        if not bookmarks:
            return {}
        tags = self._tags_of_bookmark_ids(bookmarks.values())
        return {hand_id: tags.get(bookmark_id, ()) for hand_id, bookmark_id in bookmarks.items()}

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
