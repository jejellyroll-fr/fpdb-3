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

_CONDITIONS = {
    "marked": "EXISTS (SELECT 1 FROM HandBookmarks bk WHERE bk.handId = h.id AND bk.siteId = gt.siteId "
    "AND bk.siteHandNo = h.siteHandNo)",
    "status": "EXISTS (SELECT 1 FROM HandBookmarks bk WHERE bk.handId = h.id AND bk.siteId = gt.siteId "
    "AND bk.siteHandNo = h.siteHandNo AND bk.reviewStatus = %s)",
    "tag": "EXISTS (SELECT 1 FROM HandBookmarks bk INNER JOIN HandBookmarkTags bkt ON (bkt.bookmarkId = bk.id) "
    "WHERE bk.handId = h.id AND bk.siteId = gt.siteId AND bk.siteHandNo = h.siteHandNo AND bkt.tagId = %s)",
}


def _marker(text: str, placeholder: str) -> str:
    return text.replace("%s", placeholder)  # nosemgrep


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
    """Build the conditions and their parameters; any filter at all means marked hands only.

    Tags combine as "any of" or "all of" the selected tags. A hand with several of
    the tags is still one row: every tag is its own EXISTS, never a join.
    """
    if placeholder not in {"?", "%s"}:
        raise ValueError("Unsupported SQL parameter placeholder")
    values = normalize_bookmark_filters(filters)
    clauses: list[str] = []
    params: list[Any] = []
    if values["marked"] == MARKED_ONLY:
        clauses.append(_CONDITIONS["marked"])
    if values["review"] != REVIEW_ALL:
        clauses.append(_marker(_CONDITIONS["status"], placeholder))
        params.append(values["review"])
    tag_clause = _marker(_CONDITIONS["tag"], placeholder)
    if values["tag_ids"]:
        joiner = " OR " if values["tag_mode"] == TAGS_ANY else " AND "
        clauses.append("(" + joiner.join(tag_clause for _ in values["tag_ids"]) + ")")
        params.extend(values["tag_ids"])
    return clauses, tuple(params)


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
