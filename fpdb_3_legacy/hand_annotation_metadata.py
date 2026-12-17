"""The annotations of the hands on one page, read together and never per row (#976).

The Hand Viewer used to know one thing about a hand's annotations: whether it was
a favorite, from a set read once per page. Drawing the compact Annotations column
of #976 needs more -- the tags it carries, whether it holds a note, and where it
is in the review -- and the rule that comes with them is the one #1083 set for the
tag picker: a page of annotations is read in a bounded number of statements before
the rows are built, and nothing is queried while a cell is painted.

This module is what those statements answer with, and the counter that tells a
read started before an edit from one started after it. It is Qt-free and holds no
repository, so the cash and tournament viewers, the batch readers and a test can
all speak the same shape without importing one another; :class:`HandAnnotations`
deliberately carries *whether* a note exists rather than its text, so a surface
that only needs the indicator cannot leak the private note into a cell, a tooltip
or an export.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from fpdb_3_legacy.hand_annotation_model import REVIEW_REVIEWED, REVIEW_UNREVIEWED, HandTag

__all__ = [
    "STAR_IN_FLAGS_COLUMN",
    "AnnotationGeneration",
    "HandAnnotations",
    "shared_tag_ids",
]


@dataclass(frozen=True)
class HandAnnotations:
    """A bookmarked hand's annotations: its tags, note presence and review state.

    A hand with no bookmark has no :class:`HandAnnotations` at all, so "not a
    favorite" and "a favorite holding nothing" stay two different answers -- the
    distinction the tag picker already relies on (#1083). Holding an instance is
    therefore the same statement as "this hand is a favorite".
    """

    hand_id: int
    tags: tuple[HandTag, ...] = ()
    has_note: bool = False
    review_status: str = REVIEW_UNREVIEWED

    @property
    def tag_names(self) -> tuple[str, ...]:
        """The names of the tags this hand carries, in the order the catalogue holds them."""
        return tuple(tag.name for tag in self.tags)

    @property
    def tag_ids(self) -> tuple[int, ...]:
        """The ids of the tags this hand carries, which is what a picker commits."""
        return tuple(int(tag.id) for tag in self.tags)

    @property
    def reviewed(self) -> bool:
        """Whether the hand was marked reviewed rather than still to review."""
        return self.review_status == REVIEW_REVIEWED


#: The marker a favorite hand keeps in the factual Flags column when the
#: Annotations column is hidden, as it did before #976 added one. The two are
#: never shown at once: a star in two visible columns is the defect #976 names.
STAR_IN_FLAGS_COLUMN: Final = "\u2605"


class AnnotationGeneration:
    """A counter that tells a read started before an edit from one started after.

    A page's metadata is read in one batch and then applied to the rows it was
    read for. An edit committed while that read is in flight -- a tag assigned in
    the Replayer's pane, a note saved in another tab -- would be overwritten by
    what the read saw before it, and the row would show a state the database no
    longer holds (#917 says the same of a stale worker response).

    A reader therefore takes :meth:`snapshot` before it starts and asks
    :meth:`stale` before it applies anything: a token that is no longer current
    means the answer describes an older state and must not reach a row. Every
    edit calls :meth:`bump` once, whether it came from this viewer or was noticed
    through ``refresh_if_stale``.
    """

    def __init__(self) -> None:
        self._value = 0

    @property
    def value(self) -> int:
        """The current generation, for a log line or a test."""
        return self._value

    def snapshot(self) -> int:
        """The generation a read is starting in."""
        return self._value

    def bump(self) -> int:
        """Record that annotations changed; the reads started before are stale."""
        self._value += 1
        return self._value

    def stale(self, token: int) -> bool:
        """Whether an edit landed since ``token`` was taken."""
        return token != self._value

    def __repr__(self) -> str:  # pragma: no cover - a debugging aid
        return f"AnnotationGeneration({self._value})"


def shared_tag_ids(tags: list[tuple[int, ...]]) -> tuple[int, ...]:
    """The tag ids carried by *every* one of several hands, in the first hand's order.

    A tag control open on an explicit multi-row selection shows a tag as set only
    when toggling it off would mean the same thing for each selected hand; the
    intersection is that set. An empty selection has no shared tag, which is also
    what a selection of hands carrying nothing answers.
    """
    if not tags:
        return ()
    shared = set(tags[0])
    for carried in tags[1:]:
        shared &= set(carried)
    return tuple(tag_id for tag_id in tags[0] if tag_id in shared)
