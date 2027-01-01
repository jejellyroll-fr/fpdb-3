"""The one review filter of a Hand Viewer (#976): four states, their tags, the draft.

These are the rules the two viewers and their queries lean on: an exclusive state,
tags that narrow inside it, ANY/ALL spelled out, and a draft whose edits do not
touch the applied filter until somebody applies it (#951).
"""

from __future__ import annotations

import pytest

from fpdb_3_legacy.hand_bookmark_filters import (
    MARKED_ALL,
    MARKED_ONLY,
    REVIEW_ALL,
    TAGS_ALL,
    TAGS_ANY,
    build_bookmark_clauses,
)
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, REVIEW_UNREVIEWED
from fpdb_3_legacy.hand_review_filter import (
    FILTER_ALL,
    FILTER_FAVORITES,
    FILTER_REVIEWED,
    FILTER_STATES,
    FILTER_TO_REVIEW,
    ReviewFilter,
    ReviewFilterDraft,
)


def test_the_four_states_are_the_ones_the_issue_names() -> None:
    assert FILTER_STATES == (FILTER_ALL, FILTER_FAVORITES, FILTER_TO_REVIEW, FILTER_REVIEWED)


def test_a_state_is_exclusive_and_says_what_it_asks_the_database_for() -> None:
    """Not two selectors to keep in step: one state, one pair of conditions."""
    assert ReviewFilter().bookmark_values() == {
        "marked": MARKED_ALL,
        "review": REVIEW_ALL,
        "tag_ids": [],
        "tag_mode": TAGS_ANY,
    }
    assert ReviewFilter(state=FILTER_FAVORITES).bookmark_values()["marked"] == MARKED_ONLY
    assert ReviewFilter(state=FILTER_FAVORITES).bookmark_values()["review"] == REVIEW_ALL
    assert ReviewFilter(state=FILTER_TO_REVIEW).bookmark_values()["review"] == REVIEW_UNREVIEWED
    assert ReviewFilter(state=FILTER_REVIEWED).bookmark_values()["review"] == REVIEW_REVIEWED


def test_every_state_but_all_narrows_to_favorite_hands() -> None:
    """A review is a reason to keep a hand: "to review" cannot mean an unmarked hand."""
    for state in (FILTER_FAVORITES, FILTER_TO_REVIEW, FILTER_REVIEWED):
        assert ReviewFilter(state=state).bookmark_values()["marked"] == MARKED_ONLY


def test_an_unknown_state_or_mode_is_refused_not_guessed() -> None:
    with pytest.raises(ValueError):
        ReviewFilter(state="unreviewed")
    with pytest.raises(ValueError):
        ReviewFilter(tag_mode="both")


def test_the_tags_narrow_inside_the_state_and_each_one_once() -> None:
    chosen = ReviewFilter(state=FILTER_TO_REVIEW).with_tags([3, 1, 3])
    assert chosen.tag_ids == (3, 1), "the order chosen is kept and no tag is counted twice"
    assert chosen.state == FILTER_TO_REVIEW, "choosing tags never changes the state"
    assert chosen.bookmark_values()["tag_ids"] == [3, 1]


def test_any_or_all_is_said_out_loud() -> None:
    assert ReviewFilter().with_mode(TAGS_ALL).tag_mode == TAGS_ALL
    clauses, params = build_bookmark_clauses(ReviewFilter(tag_ids=(1, 2), tag_mode=TAGS_ALL).bookmark_values())
    assert any(" AND " in clause for clause in clauses), "ALL combines the tags with AND"
    assert params == (1, 2)
    clauses, _ = build_bookmark_clauses(ReviewFilter(tag_ids=(1, 2), tag_mode=TAGS_ANY).bookmark_values())
    assert any(" OR " in clause for clause in clauses), "ANY combines them with OR"


def test_an_unfiltered_view_narrows_nothing_and_a_state_narrows_something() -> None:
    assert not ReviewFilter().narrowing
    assert ReviewFilter(state=FILTER_FAVORITES).narrowing
    assert ReviewFilter(tag_ids=(4,)).narrowing, "tags alone narrow the population"
    clauses, params = build_bookmark_clauses(ReviewFilter().bookmark_values())
    assert not clauses and not params


def test_a_deleted_tag_leaves_the_filter_rather_than_widening_it_silently() -> None:
    filter_ = ReviewFilter(state=FILTER_FAVORITES, tag_ids=(1, 2))
    assert filter_.without_tag(1).tag_ids == (2,)
    assert filter_.without_tag(9) == filter_, "dropping a tag that is not there changes nothing"


def test_editing_tags_does_not_change_what_the_population_was_read_for() -> None:
    """A tick is a draft edit: the applied filter, and the query behind it, stand (#951)."""
    draft = ReviewFilterDraft()
    draft.edit_tags([1])
    draft.edit_tags([1, 2])
    draft.edit_tags([1, 2, 3])

    assert draft.pending
    assert draft.applied == ReviewFilter(), "three ticks, no applied change"
    assert draft.draft.tag_ids == (1, 2, 3), "the summary describes the draft the person is editing"


def test_applying_hands_back_the_filter_once_and_nothing_when_unchanged() -> None:
    draft = ReviewFilterDraft()
    draft.edit_tags([7])

    assert draft.apply() == ReviewFilter(tag_ids=(7,))
    assert not draft.pending
    assert draft.apply() is None, "applying an unchanged draft is not a reload"


def test_a_state_change_is_also_a_draft_edit_until_it_is_applied() -> None:
    draft = ReviewFilterDraft()
    draft.edit_state(FILTER_TO_REVIEW)

    assert draft.applied.state == FILTER_ALL
    assert draft.apply() == ReviewFilter(state=FILTER_TO_REVIEW)
    assert draft.apply() is None


def test_the_mode_is_part_of_the_draft() -> None:
    draft = ReviewFilterDraft(ReviewFilter(tag_ids=(1, 2)))
    draft.edit_mode(TAGS_ALL)

    assert draft.applied.tag_mode == TAGS_ANY
    assert draft.apply() == ReviewFilter(tag_ids=(1, 2), tag_mode=TAGS_ALL)


def test_reverting_drops_the_edits_and_keeps_the_applied_filter() -> None:
    applied = ReviewFilter(state=FILTER_FAVORITES, tag_ids=(2,))
    draft = ReviewFilterDraft(applied)
    draft.edit_tags([])
    draft.edit_state(FILTER_REVIEWED)

    assert draft.pending
    assert draft.revert() == applied
    assert not draft.pending and draft.draft == applied


def test_a_new_draft_starts_on_the_filter_that_is_already_applied() -> None:
    applied = ReviewFilter(state=FILTER_REVIEWED, tag_ids=(4,), tag_mode=TAGS_ALL)
    draft = ReviewFilterDraft(applied)

    assert draft.draft == applied and not draft.pending


def test_deleting_tags_preserves_unapplied_edits_separately() -> None:
    draft = ReviewFilterDraft(ReviewFilter(state=FILTER_REVIEWED, tag_ids=(1, 2), tag_mode=TAGS_ALL))
    draft.edit(ReviewFilter(state=FILTER_FAVORITES, tag_ids=(2, 3)))

    assert draft.discard_missing_tags({1, 3})
    assert draft.applied == ReviewFilter(state=FILTER_REVIEWED, tag_ids=(1,), tag_mode=TAGS_ALL)
    assert draft.draft == ReviewFilter(state=FILTER_FAVORITES, tag_ids=(3,))
    assert draft.pending
    assert not draft.discard_missing_tags({1})  # Only the unapplied draft changed.
    assert draft.draft == ReviewFilter(state=FILTER_FAVORITES)
