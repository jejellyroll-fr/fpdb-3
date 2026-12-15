"""Hand favorites to a PreflopAdvisor review, after the session (#973, #981).

Qt-free glue between the favorites and the solver review that already exists
(#328): the same builder, document and file transport as the per-hand Solver
review dialog, so the file is the version 1 preflop document PreflopAdvisor's
"Load a hand review" opens. No second solver interface. Three rules:

* **Explicit.** Only the hand ids the caller names are considered, and of those
  only the ones that are favorites; nothing is added from the view, the page or
  the rest of the database.
* **Read-only on annotations.** The document describes the hand's preflop and
  actions. It carries no note, tag, review status or bookmark, so nothing a
  person wrote leaves the database, and sending a hand changes neither the hand
  nor its annotations. Recording what the solver said is the user's own step.
* **Honest about support.** A hand the review cannot describe exactly (an
  unsupported game or action sequence) is reported with the reason the review
  gave and left out; it is never mapped to a nearby situation, and it stays a
  favorite. Not having PreflopAdvisor is fine: the document is a file.

It has no tie to the live HUD and nothing here runs during play.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.hand_review_payload import (
    HandReview,
    HandReviewError,
    JsonFileTransport,
    build_hand_review,
    review_document,
)

NOT_A_FAVORITE = "not_a_favorite"
NOT_LOADED = "hand_not_loaded"


@dataclass
class HandoffReport:
    """What a hand-off did, hand by hand."""

    requested: int = 0
    exported: int = 0
    path: str = ""
    #: reason code -> hand ids left out (the review's own codes, plus ours).
    left_out: dict[str, list[int]] = field(default_factory=dict)

    @property
    def left_out_total(self) -> int:
        return sum(len(ids) for ids in self.left_out.values())


def review_support(hand: Any) -> HandReviewError | None:
    """Why ``hand`` cannot be sent for review, or None when it can.

    Asks the real review builder, so the answer can never drift from what an
    export would do.
    """
    try:
        build_hand_review(hand)
    except HandReviewError as exc:
        return exc
    return None


def hand_off_favorites(
    repo: HandBookmarkRepository,
    hand_ids: Iterable[int],
    load_hand: Callable[[int], Any | None],
    path: Path,
    *,
    generated_at: str = "",
) -> HandoffReport:
    """Write the PreflopAdvisor review document of the favorites among ``hand_ids``.

    ``load_hand`` returns the loaded hand for an id, or None when it is not
    available. Nothing is written when no hand can be described.
    """
    ids = list(dict.fromkeys(int(i) for i in hand_ids))
    report = HandoffReport(requested=len(ids))
    marked = repo.marked_among(ids) if ids else set()
    reviews: list[HandReview] = []
    for hand_id in ids:
        if hand_id not in marked:
            report.left_out.setdefault(NOT_A_FAVORITE, []).append(hand_id)
            continue
        hand = load_hand(hand_id)
        if hand is None:
            report.left_out.setdefault(NOT_LOADED, []).append(hand_id)
            continue
        # The builder that checks a hand is the one whose result is written: a hand it
        # accepts is exported as checked, and one it refuses is reported, never dropped.
        try:
            reviews.append(build_hand_review(hand, fpdb_hand_id=hand_id))
        except HandReviewError as exc:
            report.left_out.setdefault(exc.code, []).append(hand_id)
    if not reviews:
        return report
    report.path = JsonFileTransport(path).send(review_document(reviews, generated_at=generated_at))
    report.exported = len(reviews)
    return report
