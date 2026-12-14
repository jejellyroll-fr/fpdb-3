"""Batch favorite, tag and review changes over explicit hand ids (#973, #978).

Qt-free. The caller hands over the exact ids it means (a snapshot taken when
the user chose the scope) and nothing here widens them: the ids are
de-duplicated in order, applied one hand at a time through the repository, and
reported back as committed, skipped or failed. Every hand is its own
transaction, so cancelling or an error half-way leaves the finished hands
committed and the rest untouched, and the report says which is which. Running
the same batch again is harmless: each action is idempotent.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import Enum

from fpdb_3_legacy.hand_bookmarks import (
    REVIEW_REVIEWED,
    REVIEW_UNREVIEWED,
    BookmarkError,
    HandBookmark,
    HandBookmarkRepository,
    normalize_tag_name,
)
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("db")


class BatchAction(Enum):
    """What a batch does to every hand it names."""

    MARK = "mark"
    UNMARK = "unmark"
    ADD_TAG = "add_tag"  # marks the hand first: a tag needs a favorite
    REMOVE_TAG = "remove_tag"
    SET_REVIEWED = "set_reviewed"
    SET_TO_REVIEW = "set_to_review"

    @property
    def destructive(self) -> bool:
        """Removing a favorite deletes its note and tag links."""
        return self is BatchAction.UNMARK

    @property
    def needs_tag(self) -> bool:
        return self in (BatchAction.ADD_TAG, BatchAction.REMOVE_TAG)


@dataclass
class BatchReport:
    """What a batch did, hand by hand."""

    requested: int = 0
    committed: list[int] = field(default_factory=list)
    skipped: list[int] = field(default_factory=list)  # nothing to do, e.g. reviewing a hand that is not a favorite
    failed: dict[int, str] = field(default_factory=dict)
    not_attempted: list[int] = field(default_factory=list)  # left after a cancellation
    cancelled: bool = False

    @property
    def complete(self) -> bool:
        """Every requested hand was committed or had nothing to do."""
        return not self.failed and not self.cancelled and not self.not_attempted


def unique_ids(hand_ids: Iterable[object]) -> tuple[int, ...]:
    """The distinct positive integer ids, in the order given; anything else is dropped."""
    found: dict[int, None] = {}
    for value in hand_ids:
        if isinstance(value, bool):
            continue
        try:
            number = int(value)  # type: ignore[call-overload]
        except (TypeError, ValueError):
            continue
        if number > 0:
            found[number] = None
    return tuple(found)


def apply_batch(
    repo: HandBookmarkRepository,
    hand_ids: Iterable[object],
    action: BatchAction,
    *,
    tag: str | None = None,
    should_cancel: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> BatchReport:
    """Apply ``action`` to each of ``hand_ids``; one transaction per hand.

    ``should_cancel`` is asked before every hand. ``progress(done, total)`` is
    called after every hand.
    """
    if action.needs_tag and not (tag and tag.strip()):
        raise BookmarkError("This action needs a tag name")
    if action.needs_tag:
        normalize_tag_name(tag or "")  # a tag that cannot be stored fails the batch before any hand is touched
    ids = unique_ids(hand_ids)
    report = BatchReport(requested=len(ids))
    for position, hand_id in enumerate(ids):
        if should_cancel is not None and should_cancel():
            report.cancelled = True
            report.not_attempted = list(ids[position:])
            break
        try:
            changed = _apply_one(repo, hand_id, action, tag or "")
        except Exception as exc:  # noqa: BLE001 - one hand's failure is reported, the batch goes on
            log.warning("Batch %s failed for hand %s: %s", action.value, hand_id, exc)
            report.failed[hand_id] = str(exc) if isinstance(exc, BookmarkError) else "the change was not saved"
        else:
            (report.committed if changed else report.skipped).append(hand_id)
        if progress is not None:
            progress(position + 1, len(ids))
    return report


def _apply_one(repo: HandBookmarkRepository, hand_id: int, action: BatchAction, tag: str) -> bool:
    """Do the action on one hand; False when it had nothing to change."""
    if action is BatchAction.MARK:
        already = repo.is_marked(hand_id)
        repo.mark(hand_id)
        return not already
    if action is BatchAction.UNMARK:
        return repo.unmark(hand_id)
    if action is BatchAction.ADD_TAG:
        return _add_tag(repo, hand_id, tag)
    bookmark = repo.get(hand_id)
    if bookmark is None:
        return False  # only a favorite can carry a tag to remove or a review status
    if action is BatchAction.REMOVE_TAG:
        return _remove_tag(repo, bookmark, tag)
    return _set_review(repo, bookmark, action)


def _add_tag(repo: HandBookmarkRepository, hand_id: int, tag: str) -> bool:
    """Tag the hand, marking it first; a failed tag leaves a hand that was not a favorite as it was."""
    was_marked = repo.is_marked(hand_id)
    before = repo.get(hand_id)
    repo.mark(hand_id)
    try:
        repo.assign_tag(hand_id, tag)
    except Exception:
        if not was_marked:
            repo.unmark(hand_id)  # the favorite only existed for this tag
        raise
    after = repo.get(hand_id)
    return before is None or after is None or set(before.tags) != set(after.tags)


def _remove_tag(repo: HandBookmarkRepository, bookmark: HandBookmark, tag: str) -> bool:
    if tag.strip().casefold() not in {name.casefold() for name in bookmark.tags}:
        return False
    repo.unassign_tag(bookmark.hand_id, tag)
    return True


def _set_review(repo: HandBookmarkRepository, bookmark: HandBookmark, action: BatchAction) -> bool:
    status = REVIEW_REVIEWED if action is BatchAction.SET_REVIEWED else REVIEW_UNREVIEWED
    if bookmark.review_status == status:
        return False
    repo.set_review_status(bookmark.hand_id, status)
    return True
