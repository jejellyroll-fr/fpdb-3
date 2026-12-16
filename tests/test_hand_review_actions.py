"""Removing a favorite: what it deletes, and what it refuses to delete (#1081)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, HandBookmarkRepository
from fpdb_3_legacy.hand_review_actions import (
    REMOVAL_DRAFT,
    REMOVAL_NOTE,
    REMOVAL_REVIEWED,
    REMOVAL_TAGS,
    HandReviewService,
    StaleAnnotationState,
    removal_reasons,
)
from tests.bookmark_db import open_bookmark_db
from tests.test_hand_bookmarks import _hand_ids


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    yield from open_bookmark_db(tmp_path)


@pytest.fixture
def service(db: Database) -> HandReviewService:
    return HandReviewService(HandBookmarkRepository(db))


def _count(db: Database, table: str) -> int:
    """Row count of one of the tables this file reads; the statements are the only SQL."""
    statements = {
        "Hands": "SELECT COUNT(*) FROM Hands",
        "HandsPlayers": "SELECT COUNT(*) FROM HandsPlayers",
        "HandsActions": "SELECT COUNT(*) FROM HandsActions",
        "HandBookmarks": "SELECT COUNT(*) FROM HandBookmarks",
        "HandBookmarkTags": "SELECT COUNT(*) FROM HandBookmarkTags",
    }
    cursor = db.get_cursor()
    cursor.execute(statements[table])
    return int(cursor.fetchone()[0])


def test_a_hand_that_is_not_a_favorite_has_nothing_to_remove(service: HandReviewService, db: Database) -> None:
    assert service.removal(_hand_ids(db)[0]) is None


def test_a_bare_favorite_is_removed_without_a_question(service: HandReviewService, db: Database) -> None:
    hand = _hand_ids(db)[0]
    service.mark(hand)

    removal = service.removal(hand)

    assert removal is not None and removal.site_hand_no
    assert not removal.destructive, "nothing is lost, so no confirmation is needed"
    assert not removal.reasons


def test_every_annotation_that_would_go_is_named(service: HandReviewService, db: Database) -> None:
    hand = _hand_ids(db)[0]
    repo = service.repo
    repo.mark(hand)
    repo.set_note(hand, "hero call with the second pair")
    repo.assign_tag(hand, "bluff")
    repo.set_review_status(hand, REVIEW_REVIEWED)

    removal = service.removal(hand)

    assert removal is not None
    assert removal.destructive
    assert removal.reasons == (REMOVAL_NOTE, REMOVAL_TAGS, REMOVAL_REVIEWED)


def test_an_unsaved_draft_counts_as_a_loss(service: HandReviewService, db: Database) -> None:
    hand = _hand_ids(db)[0]
    service.mark(hand)

    removal = service.removal(hand, dirty_draft=True)

    assert removal is not None and removal.reasons == (REMOVAL_DRAFT,)
    assert removal.destructive, "the pane's unsaved note and status go with the bookmark"


def test_the_draft_is_reported_last(service: HandReviewService, db: Database) -> None:
    hand = _hand_ids(db)[0]
    service.repo.mark(hand)
    service.repo.set_note(hand, "saved")

    removal = service.removal(hand, dirty_draft=True)

    assert removal is not None and removal.reasons == (REMOVAL_NOTE, REMOVAL_DRAFT)


def test_removal_reasons_of_no_bookmark_is_empty() -> None:
    assert not removal_reasons(None)


def test_removing_deletes_the_annotation_rows_and_nothing_else(service: HandReviewService, db: Database) -> None:
    hand = _hand_ids(db)[0]
    repo = service.repo
    repo.mark(hand)
    repo.set_note(hand, "hero call")
    repo.assign_tag(hand, "bluff")
    repo.set_review_status(hand, REVIEW_REVIEWED)
    hands, players, actions = _count(db, "Hands"), _count(db, "HandsPlayers"), _count(db, "HandsActions")
    removal = service.removal(hand)

    assert removal is not None
    assert service.remove(removal) is True

    assert repo.get(hand) is None
    assert _count(db, "HandBookmarks") == 0 and _count(db, "HandBookmarkTags") == 0
    assert [tag.name for tag in repo.list_tags() if tag.name.casefold() == "bluff"] == ["Bluff"], (
        "the tag definition stays"
    )
    assert (_count(db, "Hands"), _count(db, "HandsPlayers"), _count(db, "HandsActions")) == (
        hands,
        players,
        actions,
    )


def test_a_bookmark_already_gone_is_not_an_error(service: HandReviewService, db: Database) -> None:
    hand = _hand_ids(db)[0]
    service.mark(hand)
    removal = service.removal(hand)
    assert removal is not None
    service.repo.unmark(hand)

    assert service.remove(removal) is False


def test_an_annotation_saved_while_the_question_was_open_aborts_the_removal(
    service: HandReviewService, db: Database
) -> None:
    hand = _hand_ids(db)[0]
    repo = service.repo
    repo.mark(hand)
    repo.set_note(hand, "what the user was shown")
    removal = service.removal(hand)
    assert removal is not None
    # Another window saves a note while the confirmation is open.
    repo.set_note(hand, "typed in the other window")

    with pytest.raises(StaleAnnotationState):
        service.remove(removal)

    bookmark = repo.get(hand)
    assert bookmark is not None and bookmark.note == "typed in the other window", "the other edit survives"


def test_a_tag_added_while_the_question_was_open_aborts_the_removal(
    service: HandReviewService, db: Database
) -> None:
    hand = _hand_ids(db)[0]
    repo = service.repo
    repo.mark(hand)
    repo.set_note(hand, "note")
    removal = service.removal(hand)
    assert removal is not None
    repo.assign_tag(hand, "river")

    with pytest.raises(StaleAnnotationState):
        service.remove(removal)

    assert repo.get(hand) is not None


def test_saving_a_review_writes_the_note_and_the_status_in_one_statement(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand = _hand_ids(db)[0]
    repo.mark(hand)
    written: list[str] = []
    original = repo._run

    def recording(name: str, params: tuple = ()) -> Any:
        written.append(name)
        return original(name, params)

    repo._run = recording  # type: ignore[method-assign]
    repo.set_note_and_status(hand, "hero call", REVIEW_REVIEWED)

    assert [name for name in written if name.startswith("bookmark_set")] == ["bookmark_set_note_and_status"]
    bookmark = repo.get(hand)
    assert bookmark is not None
    assert (bookmark.note, bookmark.review_status) == ("hero call", REVIEW_REVIEWED)


def test_a_failed_review_save_leaves_both_fields_as_they_were(db: Database, monkeypatch) -> None:
    repo = HandBookmarkRepository(db)
    hand = _hand_ids(db)[0]
    repo.mark(hand)

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("disk full")

    monkeypatch.setattr(repo, "_run", broken)
    with pytest.raises(OSError):
        repo.set_note_and_status(hand, "typed", REVIEW_REVIEWED)

    monkeypatch.undo()
    bookmark = repo.get(hand)
    assert bookmark is not None
    assert (bookmark.note, bookmark.review_status) == ("", "unreviewed"), "no half-saved review"
