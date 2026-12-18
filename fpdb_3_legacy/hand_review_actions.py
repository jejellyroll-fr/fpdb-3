"""What removing a favorite deletes, and the one place that decides it (#1081).

A favorite *is* a bookmark row: its private note, its review status and its tag
links live in it. Taking the bookmark away takes them with it. The Hand Viewer's
context menu used to do that on a single click (#1081), while the Replayer's pane
asked first, so the same action destroyed annotations through one route and
protected them through the other.

This module is that rule, Qt-free: every route -- the cash and tournament viewers,
the Replayer's pane, the context menu, batch and keyboard paths, and the Study
Explorer and HUD routes #973 plans -- asks :meth:`HandReviewService.removal` what
the action would delete and gets the same answer, then shows it however that
surface can. No dialog lives here; :func:`fpdb_3_legacy.hand_bookmark_dialogs.
confirm_favorite_removal` is the Qt adapter that turns the codes into a question.

The removal is also *bound to what was shown*: the identity and the annotations
are captured before the user is asked, and :meth:`HandReviewService.remove`
re-reads them before deleting anything. A note typed in another window while the
question was open aborts the removal instead of being destroyed.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

from fpdb_3_legacy.hand_annotation_model import HandTag
from fpdb_3_legacy.hand_bookmarks import (
    REVIEW_REVIEWED,
    BookmarkError,
    HandBookmark,
    HandBookmarkRepository,
)

#: An unmark deletes these, as codes a caller turns into its own wording: the
#: repository stays free of presentation, and every surface names the same losses.
REMOVAL_NOTE: Final[str] = "note"
REMOVAL_TAGS: Final[str] = "tags"
REMOVAL_REVIEWED: Final[str] = "reviewed"
REMOVAL_DRAFT: Final[str] = "draft"

#: The codes in the order they are reported: what is already stored, the note
#: first, then what was only typed and is not saved yet.
REMOVAL_ORDER: Final[tuple[str, ...]] = (REMOVAL_NOTE, REMOVAL_TAGS, REMOVAL_REVIEWED, REMOVAL_DRAFT)


class StaleAnnotationState(BookmarkError):
    """The annotations changed between the question and the answer, so nothing was deleted."""


@dataclass(frozen=True)
class FavoriteRemoval:
    """What removing one hand's favorite would delete, captured before asking.

    It carries the identity the question is about: a confirmation left open while
    the viewer plays the next hand still removes *that* hand's favorite or nothing
    at all, never whichever hand happens to be on screen when the answer arrives.
    """

    hand_id: int
    site_hand_no: str
    #: The :data:`REMOVAL_ORDER`-ordered codes of what would be lost; empty when
    #: the bookmark holds nothing, which is the one case that may go without asking.
    reasons: tuple[str, ...]
    #: The stored annotations the question was asked about, re-read before deleting.
    note: str
    review_status: str
    tags: tuple[str, ...]

    @property
    def destructive(self) -> bool:
        """Whether the removal would delete something the user saved or typed."""
        return bool(self.reasons)


def removal_reasons(bookmark: HandBookmark | None, *, dirty_draft: bool = False) -> tuple[str, ...]:
    """The codes of what removing ``bookmark`` would delete, in :data:`REMOVAL_ORDER`.

    ``dirty_draft`` is the caller's unsaved note and status: the repository cannot
    see them, and the pane that holds them knows they would go with the bookmark.
    """
    found: list[str] = []
    if bookmark is not None and bookmark.note:
        found.append(REMOVAL_NOTE)
    if bookmark is not None and bookmark.tags:
        found.append(REMOVAL_TAGS)
    if bookmark is not None and bookmark.review_status == REVIEW_REVIEWED:
        found.append(REMOVAL_REVIEWED)
    if dirty_draft:
        found.append(REMOVAL_DRAFT)
    return tuple(reason for reason in REMOVAL_ORDER if reason in found)


class HandReviewService:
    """Favorite and annotation actions over a repository, with no dialog and no widget.

    One service per database: it holds nothing but the repository, so a surface can
    build it on demand and let it go.
    """

    def __init__(self, repo: HandBookmarkRepository) -> None:
        self.repo = repo

    def is_favorite(self, hand_id: int) -> bool:
        """Whether ``hand_id`` is a favorite of a hand still stored as it was."""
        return self.repo.is_marked(int(hand_id))

    def mark(self, hand_id: int) -> bool:
        """Favorite ``hand_id``, keeping any annotation an existing bookmark holds; True."""
        self.repo.mark(int(hand_id))
        return True

    def removal(self, hand_id: int, *, dirty_draft: bool = False) -> FavoriteRemoval | None:
        """What removing the favorite of ``hand_id`` would delete, or None if it is not one."""
        hand_id = int(hand_id)
        bookmark = self.repo.get(hand_id)
        if bookmark is None:
            return None
        return FavoriteRemoval(
            hand_id=hand_id,
            site_hand_no=bookmark.site_hand_no,
            reasons=removal_reasons(bookmark, dirty_draft=dirty_draft),
            note=bookmark.note,
            review_status=bookmark.review_status,
            tags=bookmark.tags,
        )

    # -- tags -------------------------------------------------------------
    def tags_of(self, hand_id: int) -> tuple[HandTag, ...]:
        """The tags ``hand_id`` carries, by identity, in one bounded read.

        A picker needs ids, not names: a name would have to be matched again to
        know which tag a toggle meant, and the two statements of
        ``tags_for_hand_ids`` read a whole page without a query per hand (#1083).
        """
        hand_id = int(hand_id)
        return self.repo.tags_for_hand_ids([hand_id]).get(hand_id, ())

    def assign_tag(self, hand_id: int, tag_id: int) -> bool:
        """Give ``hand_id`` one more tag; True when that made it a favorite.

        A tag link lives in a bookmark, so tagging a stored hand that is not a
        favorite yet makes it one under the current domain semantics -- the
        picker can then mark a hand with one click, with no preliminary dialog and
        no second repository (#1083). Every other annotation the bookmark holds is
        kept: marking is idempotent and the other tag links are passed back
        untouched.
        """
        hand_id, tag_id = int(hand_id), int(tag_id)
        was_favorite = self.repo.is_marked(hand_id)
        self.repo.mark(hand_id)
        current = {tag.id for tag in self.tags_of(hand_id)}
        self.repo.set_tag_ids(hand_id, current | {tag_id})
        return not was_favorite

    def create_tag_on(self, name: str, hand_ids: Iterable[int]) -> tuple[HandTag, bool]:
        """Create the tag ``name`` and put it on every hand; True when that made a favorite.

        What the *New tag* field of the shared picker asks for, wherever it is shown.
        A name that already exists is that tag, not an error, and a name that is
        refused is refused before any hand is touched, so nothing becomes a favorite
        for a tag that was never created.
        """
        tag = self.repo.create_tag(name)
        favourited = False
        for hand_id in hand_ids:
            favourited = self.assign_tag(hand_id, tag.id) or favourited
        return tag, favourited

    def unassign_tag(self, hand_id: int, tag_id: int) -> bool:
        """Remove one tag from ``hand_id``, leaving the others exactly where they are."""
        hand_id, tag_id = int(hand_id), int(tag_id)
        current = {tag.id for tag in self.tags_of(hand_id)}
        if tag_id not in current:
            return False
        self.repo.set_tag_ids(hand_id, current - {tag_id})
        return True

    def clear_tags(self, hand_id: int) -> bool:
        """Remove every tag from ``hand_id``; True when it carried any.

        The favorite, its note and its review status stay: clearing tags is not
        unmarking, and a confirmation left open across a reload cannot reach the
        wrong hand because the id is read once, here (#1081, #1083).
        """
        hand_id = int(hand_id)
        current = {tag.id for tag in self.tags_of(hand_id)}
        if not current:
            return False
        self.repo.set_tag_ids(hand_id, ())
        return True

    def remove(self, removal: FavoriteRemoval) -> bool:
        """Delete exactly what ``removal`` described; True when a bookmark went.

        Raises :class:`StaleAnnotationState` when the stored annotations are no
        longer the ones the user was shown, and deletes nothing then: the other
        edit is somebody's work, and losing it silently is the bug this prevents.
        A bookmark that is already gone is not a failure -- returns False.
        """
        current = self.repo.get(removal.hand_id)
        if current is None:
            return False
        if (current.note, current.review_status, current.tags) != (
            removal.note,
            removal.review_status,
            removal.tags,
        ):
            raise StaleAnnotationState(
                f"The annotations of hand {removal.hand_id} changed while they were being removed"
            )
        return self.repo.unmark(removal.hand_id)


__all__ = [
    "REMOVAL_DRAFT",
    "REMOVAL_NOTE",
    "REMOVAL_ORDER",
    "REMOVAL_REVIEWED",
    "REMOVAL_TAGS",
    "FavoriteRemoval",
    "HandReviewService",
    "StaleAnnotationState",
    "removal_reasons",
]
