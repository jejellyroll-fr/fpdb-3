"""WHERE conditions that narrow the Hand Viewer to favorite hands (#973, #976).

The conditions are meant for the viewer's outer ``Hands h / Gametypes gt`` query, so
they select hand ids before paging, never page by page. A hand counts as a favorite
only while its bookmark is live (same room and room hand number as when it was
marked), as in ``sql_queries_bookmarks``. Each condition is a fixed text with one
value marker at most; the values travel as parameters.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .hand_bookmarks import REVIEW_STATUSES

MARKED_ALL = "all"
MARKED_ONLY = "marked"
TAGS_ANY = "any"
TAGS_ALL = "all"
REVIEW_ALL = "all"

def normalize_bookmark_filters(filters: Mapping[str, Any]) -> dict[str, Any]:
    """Return the review filters, validated; a bad value raises ``ValueError``."""
    marked = filters.get("marked") or MARKED_ALL
    if marked not in {MARKED_ALL, MARKED_ONLY}:
        raise ValueError("Unsupported marked-hand filter")
    review = filters.get("review") or REVIEW_ALL
    if review != REVIEW_ALL and review not in REVIEW_STATUSES:
        raise ValueError("Unsupported review status filter")
    mode = filters.get("tag_mode") or TAGS_ANY
    if mode not in {TAGS_ANY, TAGS_ALL}:
        raise ValueError("Unsupported tag filter mode")
    tag_ids: Sequence[Any] = filters.get("tag_ids") or ()
    return {
        "marked": marked,
        "review": review,
        "tag_mode": mode,
        "tag_ids": tuple(dict.fromkeys(int(tag_id) for tag_id in tag_ids)),
    }


def bookmark_filters_active(filters: Mapping[str, Any]) -> bool:
    """Whether the filters narrow the hands at all."""
    values = normalize_bookmark_filters(filters)
    return values["marked"] != MARKED_ALL or values["review"] != REVIEW_ALL or bool(values["tag_ids"])


def build_bookmark_clauses(
    filters: Mapping[str, Any],
    placeholder: str = "%s",
) -> tuple[list[str], tuple[Any, ...]]:
    """Build a live-bookmark membership condition with bound tag and status values."""
    if placeholder not in {"?", "%s"}:
        raise ValueError("Unsupported SQL parameter placeholder")
    values = normalize_bookmark_filters(filters)
    if not bookmark_filters_active(values):
        return [], ()
    conditions = ["bk.siteId = bg.siteId", "bk.siteHandNo = bh.siteHandNo"]
    params: list[Any] = []
    if values["review"] != REVIEW_ALL:
        conditions.append("bk.reviewStatus = " + placeholder)
        params.append(values["review"])
    if values["tag_ids"]:
        joiner = " OR " if values["tag_mode"] == TAGS_ANY else " AND "
        # Only the validated driver placeholder is interpolated.
        tag_clause = ("EXISTS (SELECT 1 FROM HandBookmarkTags bkt WHERE bkt.bookmarkId = bk.id "  # nosemgrep  # nosec B608
                      "AND bkt.tagId = " + placeholder + ")")
        conditions.append("(" + joiner.join(tag_clause for _ in values["tag_ids"]) + ")")
        params.extend(values["tag_ids"])
    # Select live bookmark IDs once. Correlating each condition with every
    # hand and player row repeats the same lookup over the whole date range.
    # Status and tags already imply a bookmark with the matching room identity.
    clause = ("h.id IN (SELECT bk.handId FROM HandBookmarks bk "  # nosemgrep  # nosec B608
              "JOIN Hands bh ON bh.id = bk.handId JOIN Gametypes bg ON bg.id = bh.gametypeId WHERE "
              + " AND ".join(conditions) + ")")
    return [clause], tuple(params)


__all__ = [
    "MARKED_ALL",
    "MARKED_ONLY",
    "REVIEW_ALL",
    "TAGS_ALL",
    "TAGS_ANY",
    "bookmark_filters_active",
    "build_bookmark_clauses",
    "normalize_bookmark_filters",
]
