"""The one review filter of a Hand Viewer: four states and the tags they narrow (#976).

Qt-free on purpose. What narrows the population is a value, not a widget, so the
cash viewer and the tournament one narrow theirs the same way, and the rules the
issue is about -- the filter is decided before paging, and editing a draft is not
the same as applying it -- can be tested without a window (#951).

Four states, never five and never two: **All hands**, **Favorites**, **To review**
and **Reviewed**. They are exclusive, so no reachable state says "unreviewed *and*
reviewed", and none of them is the splash-pot filter the viewer shows beside it.
The tags are a narrowing *inside* the state: a hand matches the selected tags as
"any of" or "all of" them, and a tag condition implies a live bookmark of its own,
which is what keeps a tagged hand from being shown as an unbookmarked one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from fpdb_3_legacy.hand_bookmark_filters import MARKED_ALL, MARKED_ONLY, REVIEW_ALL, TAGS_ALL, TAGS_ANY
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, REVIEW_UNREVIEWED

__all__ = [
    "FILTER_ALL",
    "FILTER_FAVORITES",
    "FILTER_REVIEWED",
    "FILTER_STATES",
    "FILTER_TO_REVIEW",
    "ReviewFilter",
    "ReviewFilterDraft",
]

#: Every hand the sidebar's own criteria match, favorites or not.
FILTER_ALL: Final = "all"
#: Favorite hands, whatever they are in the review.
FILTER_FAVORITES: Final = "favorites"
#: Favorite hands still waiting for their review.
FILTER_TO_REVIEW: Final = "to_review"
#: Favorite hands somebody has reviewed.
FILTER_REVIEWED: Final = "reviewed"

#: The four states, in the order a person reads them: everything, then the two
#: ends of the review, then the finished ones.
FILTER_STATES: Final = (FILTER_ALL, FILTER_FAVORITES, FILTER_TO_REVIEW, FILTER_REVIEWED)

#: What each state asks the database for, as ``build_bookmark_clauses`` reads it.
_STATE_VALUES: Final[dict[str, tuple[str, str]]] = {
    FILTER_ALL: (MARKED_ALL, REVIEW_ALL),
    FILTER_FAVORITES: (MARKED_ONLY, REVIEW_ALL),
    FILTER_TO_REVIEW: (MARKED_ONLY, REVIEW_UNREVIEWED),
    FILTER_REVIEWED: (MARKED_ONLY, REVIEW_REVIEWED),
}


def _tag_ids(tag_ids: Any) -> tuple[int, ...]:
    """The tag ids as a tuple, in the order given and each one once."""
    return tuple(dict.fromkeys(int(tag_id) for tag_id in (tag_ids or ())))


@dataclass(frozen=True)
class ReviewFilter:
    """One review filter: a state, the tags it narrows by, and how they combine.

    A value object, so the same filter can be held as the applied one and as a
    draft of the one being edited, and "did this change?" is a comparison rather
    than a flag somebody has to remember to set.
    """

    state: str = FILTER_ALL
    tag_ids: tuple[int, ...] = ()
    tag_mode: str = TAGS_ANY

    def __post_init__(self) -> None:
        if self.state not in FILTER_STATES:
            raise ValueError(f"Unsupported review filter state: {self.state!r}")
        if self.tag_mode not in {TAGS_ANY, TAGS_ALL}:
            raise ValueError(f"Unsupported tag filter mode: {self.tag_mode!r}")
        object.__setattr__(self, "tag_ids", _tag_ids(self.tag_ids))

    def with_state(self, state: str) -> ReviewFilter:
        """The same tags, under another state."""
        return ReviewFilter(state=state, tag_ids=self.tag_ids, tag_mode=self.tag_mode)

    def with_tags(self, tag_ids: Any) -> ReviewFilter:
        """The same state, narrowing by these tags instead."""
        return ReviewFilter(state=self.state, tag_ids=_tag_ids(tag_ids), tag_mode=self.tag_mode)

    def without_tag(self, tag_id: int) -> ReviewFilter:
        """The same state, with one tag dropped: a deleted tag cannot stay a filter."""
        return self.with_tags(tag_id_ for tag_id_ in self.tag_ids if tag_id_ != int(tag_id))

    def with_mode(self, mode: str) -> ReviewFilter:
        """The same tags, combined as any-of or all-of instead."""
        return ReviewFilter(state=self.state, tag_ids=self.tag_ids, tag_mode=mode)

    @property
    def narrowing(self) -> bool:
        """Whether the filter narrows the population at all."""
        return self.state != FILTER_ALL or bool(self.tag_ids)

    def bookmark_values(self) -> dict[str, Any]:
        """The values ``build_bookmark_clauses`` turns into the population's WHERE."""
        marked, review = _STATE_VALUES[self.state]
        return {
            "marked": marked,
            "review": review,
            "tag_ids": list(self.tag_ids),
            "tag_mode": self.tag_mode,
        }


@dataclass
class ReviewFilterDraft:
    """The applied review filter and the one being edited, kept apart (#951).

    A person choosing several tags ticks several times; a viewer that reads the
    query on every tick reloads the population for each of them, and the page it
    ends on is the one that happened to be read last. The draft takes the ticks,
    the summary a surface shows describes the draft so the person sees what they
    are about to apply, and the query runs once, on the filter that was applied.
    """

    applied: ReviewFilter = field(default_factory=ReviewFilter)
    draft: ReviewFilter = field(default_factory=ReviewFilter)

    def __post_init__(self) -> None:
        self.draft = self.applied

    @property
    def pending(self) -> bool:
        """Whether the draft differs from what the population was read for."""
        return self.draft != self.applied

    def edit(self, draft: ReviewFilter) -> ReviewFilter:
        """Take ``draft`` as the filter being edited, and say what it is now."""
        self.draft = draft
        return self.draft

    def edit_state(self, state: str) -> ReviewFilter:
        """A state change narrows at once: it is one choice, not several ticks."""
        return self.edit(self.draft.with_state(state))

    def edit_tags(self, tag_ids: Any) -> ReviewFilter:
        """A tag tick edits the draft and nothing else."""
        return self.edit(self.draft.with_tags(tag_ids))

    def edit_mode(self, mode: str) -> ReviewFilter:
        """ANY or ALL edits the draft and nothing else."""
        return self.edit(self.draft.with_mode(mode))

    def apply(self) -> ReviewFilter | None:
        """Apply the draft; the filter to read the population for, or None if unchanged."""
        if not self.pending:
            return None
        self.applied = self.draft
        return self.applied

    def discard_missing_tags(self, known: set[int]) -> bool:
        """Remove deleted tags independently and report whether the displayed filter changed."""
        previous = self.applied
        self.applied = self.applied.with_tags(tag for tag in self.applied.tag_ids if tag in known)
        self.draft = self.draft.with_tags(tag for tag in self.draft.tag_ids if tag in known)
        return self.applied != previous

    def revert(self) -> ReviewFilter:
        """Drop the draft, for a surface closed without applying it."""
        self.draft = self.applied
        return self.applied
