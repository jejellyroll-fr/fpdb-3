"""Batch favorite, tag and review changes (#973, #978)."""

from __future__ import annotations

import pytest

from fpdb_3_legacy.hand_bookmark_batch import BatchAction, apply_batch, unique_ids
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, BookmarkError, HandBookmarkRepository
from tests.test_hand_bookmarks import _count, _hand_ids, db  # noqa: F401


def test_ids_are_distinct_ordered_and_cleaned() -> None:
    assert unique_ids([5, "3", 5, 0, -1, True, None, "x", 3.0]) == (5, 3)


def test_marking_a_batch_is_idempotent_and_reports_each_hand(db) -> None:  # noqa: F811
    ids = _hand_ids(db)[:4]
    repo = HandBookmarkRepository(db)
    repo.mark(ids[0])

    first = apply_batch(repo, [*ids, ids[1]], BatchAction.MARK)
    again = apply_batch(repo, ids, BatchAction.MARK)

    assert first.requested == 4 and first.committed == ids[1:] and first.skipped == [ids[0]]
    assert first.complete
    assert again.committed == [] and again.skipped == ids
    assert repo.marked_hand_ids() == sorted(ids)


def test_tagging_marks_first_and_removing_a_tag_keeps_the_favorite(db) -> None:  # noqa: F811
    a, b = _hand_ids(db)[:2]
    repo = HandBookmarkRepository(db)
    repo.mark(a)

    tagged = apply_batch(repo, [a, b], BatchAction.ADD_TAG, tag="Bluff")
    removed = apply_batch(repo, [a, b], BatchAction.REMOVE_TAG, tag="bluff")
    nothing = apply_batch(repo, [a, b], BatchAction.REMOVE_TAG, tag="bluff")

    assert tagged.committed == [a, b] and removed.committed == [a, b]
    assert nothing.committed == [] and nothing.skipped == [a, b]
    assert repo.is_marked(a) and repo.is_marked(b)
    assert repo.get(a).tags == ()  # type: ignore[union-attr]


def test_review_status_only_applies_to_favorites(db) -> None:  # noqa: F811
    a, b = _hand_ids(db)[:2]
    repo = HandBookmarkRepository(db)
    repo.mark(a)

    report = apply_batch(repo, [a, b], BatchAction.SET_REVIEWED)

    assert report.committed == [a] and report.skipped == [b]
    assert repo.get(a).review_status == REVIEW_REVIEWED  # type: ignore[union-attr]
    assert not repo.is_marked(b)  # reviewing never creates a favorite


def test_unmarking_removes_note_and_links_but_not_the_tag(db) -> None:  # noqa: F811
    a = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(a)
    repo.set_note(a, "n")
    repo.assign_tag(a, "keep")

    report = apply_batch(repo, [a], BatchAction.UNMARK)

    assert report.committed == [a] and BatchAction.UNMARK.destructive
    assert [t.name for t in repo.list_tags()] == ["keep"]


def test_a_failing_hand_is_reported_and_the_rest_still_commit(db) -> None:  # noqa: F811
    a, b = _hand_ids(db)[:2]
    missing = max(_hand_ids(db)) + 500
    repo = HandBookmarkRepository(db)

    report = apply_batch(repo, [a, missing, b], BatchAction.MARK)

    assert report.committed == [a, b]
    assert list(report.failed) == [missing]
    assert not report.complete


def test_cancelling_keeps_the_finished_hands_and_names_the_rest(db) -> None:  # noqa: F811
    ids = _hand_ids(db)[:4]
    repo = HandBookmarkRepository(db)
    seen: list[tuple[int, int]] = []

    report = apply_batch(
        repo,
        ids,
        BatchAction.MARK,
        should_cancel=lambda: len(seen) >= 2,
        progress=lambda done, total: seen.append((done, total)),
    )

    assert report.cancelled and report.committed == ids[:2] and report.not_attempted == ids[2:]
    assert repo.marked_hand_ids() == sorted(ids[:2])
    assert seen == [(1, 4), (2, 4)]
    assert not report.complete


def test_a_tag_action_without_a_tag_is_refused_before_touching_anything(db) -> None:  # noqa: F811
    with pytest.raises(BookmarkError):
        apply_batch(HandBookmarkRepository(db), _hand_ids(db)[:2], BatchAction.ADD_TAG, tag="  ")
    assert _count(db, "HandBookmarks") == 0


def test_a_batch_never_touches_hands_or_statistics(db) -> None:  # noqa: F811
    before = (_count(db, "Hands"), _count(db, "HudCache"))
    apply_batch(HandBookmarkRepository(db), _hand_ids(db), BatchAction.MARK)
    assert (_count(db, "Hands"), _count(db, "HudCache")) == before
