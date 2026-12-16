"""Favorite and to-review hands of a set of sessions (#973, #977).

Qt-free. A session is the exact tuple of hand ids the Session Viewer built, so
the counts and the drill-down use the very population the session is made of:
the hero, site and date filters have already decided it. A hand counts once
whatever its tags, because a bookmark is one row per hand; reviewing a hand
moves it out of "to review" and never out of "favorites".
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from fpdb_3_legacy.hand_bookmarks import REVIEW_UNREVIEWED, HandBookmarkRepository


@dataclass(frozen=True)
class SessionReview:
    """The favorite hands of one session and those of them still to review."""

    favorites: tuple[int, ...] = ()
    to_review: tuple[int, ...] = ()


def session_reviews(repo: HandBookmarkRepository, sessions: Iterable[Sequence[int]]) -> list[SessionReview]:
    """One :class:`SessionReview` per session, from a single read of the bookmarks.

    Bookmarks are few, so they are read once and intersected with each session
    here; the cost does not grow with the hands in a session. Hand ids keep the
    session's own order and are each reported once.
    """
    status_of = {b.hand_id: b.review_status for b in repo.list_marked()}
    reviews = []
    for hand_ids in sessions:
        favorites = tuple(dict.fromkeys(h for h in hand_ids if h in status_of))
        pending = tuple(h for h in favorites if status_of[h] == REVIEW_UNREVIEWED)
        reviews.append(SessionReview(favorites, pending))
    return reviews
