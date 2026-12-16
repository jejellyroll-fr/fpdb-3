"""Manual review predicates for the analytics filter registry (#973, #979).

The filters ``favorite``, ``review_status``, ``hand_tag_any`` and
``hand_tag_all`` narrow an analytics query to hands the user bookmarked,
reviewed or tagged by hand. They are the registry's own filters, compiled with
bound parameters like the others, not a second query language.

Every predicate is a correlated ``EXISTS`` on the hand, never a join, so a hand
with several tags is still one hand and no count, profit or denominator is
inflated. A bookmark matches a hand only on the hand id *and* its room and room
hand number, the same rule the Hand Viewer filter uses, so an id reused after a
deletion cannot borrow someone else's annotation.

These are hand-scoped selections made by a person. They are samples, not a
representative field baseline, and say nothing about whether a decision in the
hand was good or interesting; callers label them as such.

A tag is named by id. :func:`missing_tag_ids` lets a saved definition find ids
that no longer exist so it can say so; a missing id in ``hand_tag_any`` matches
nothing, and an empty list is refused, so a stale tag never widens a result.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Final

from fpdb_3_legacy.hand_bookmarks import REVIEW_STATUSES, HandBookmarkRepository

#: The filter names this module compiles.
REVIEW_FILTERS: Final = ("favorite", "review_status", "hand_tag_any", "hand_tag_all")

_SAME_HAND = "bk.handId = H.id AND bk.siteId = G.siteId AND bk.siteHandNo = H.siteHandNo"

# Fixed statements: the only substitutions are the driver's placeholder and the
# count of placeholders, both produced here, never a value from a caller.
_FAVORITE_SQL = "@KW (SELECT 1 FROM HandBookmarks bk WHERE @SAME)"
_STATUS_SQL = "EXISTS (SELECT 1 FROM HandBookmarks bk WHERE @SAME AND bk.reviewStatus IN (@MARKS))"
_ONE_TAG_SQL = (
    "EXISTS (SELECT 1 FROM HandBookmarks bk INNER JOIN HandBookmarkTags bkt ON bkt.bookmarkId = bk.id "
    "WHERE @SAME AND bkt.tagId = @PH)"
)


def _tag_ids(value: Any, name: str) -> list[int]:
    items = [value] if isinstance(value, (int, str)) and not isinstance(value, bool) else list(value or [])
    ids: list[int] = []
    for item in items:
        if isinstance(item, bool):
            raise ValueError(f"{name}: {item!r} is not a tag id")
        try:
            number = int(item)
        except (TypeError, ValueError):
            raise ValueError(f"{name}: {item!r} is not a tag id") from None
        if number <= 0:
            raise ValueError(f"{name}: {item!r} is not a tag id")
        ids.append(number)
    if not ids:
        raise ValueError(f"{name} needs at least one tag id; an empty list would match every hand")
    return list(dict.fromkeys(ids))


def compile_review_filter(name: str, value: Any, placeholder: str) -> tuple[list[str], list[Any]]:
    """One review filter to (SQL conditions, bound parameters)."""
    if name == "favorite":
        keyword = "EXISTS" if bool(value) else "NOT EXISTS"
        return [_FAVORITE_SQL.replace("@KW", keyword).replace("@SAME", _SAME_HAND)], []
    if name == "review_status":
        statuses = [value] if isinstance(value, str) else list(value or [])
        bad = [s for s in statuses if s not in REVIEW_STATUSES]
        if bad or not statuses:
            raise ValueError(f"review_status must be one of {list(REVIEW_STATUSES)}, got {statuses!r}")
        marks = ", ".join([placeholder] * len(statuses))
        return [_STATUS_SQL.replace("@SAME", _SAME_HAND).replace("@MARKS", marks)], list(statuses)
    if name in ("hand_tag_any", "hand_tag_all"):
        ids = _tag_ids(value, name)
        one_tag = _ONE_TAG_SQL.replace("@SAME", _SAME_HAND).replace("@PH", placeholder)
        joiner = " OR " if name == "hand_tag_any" else " AND "
        return ["(" + joiner.join([one_tag] * len(ids)) + ")"], ids
    raise ValueError(f"Not a review filter: {name!r}")


def missing_tag_ids(repo: HandBookmarkRepository, tag_ids: Iterable[int]) -> list[int]:
    """The ids in ``tag_ids`` that name no tag any more (deleted since a definition was saved).

    A hidden tag counts as present: the row is still there and its assignments still
    match, so a saved definition that names a removed preset is not reported stale
    and nothing rewrites the id it holds (#1082).
    """
    known = {tag.id for tag in repo.list_tags(include_hidden=True)}
    return [int(i) for i in dict.fromkeys(tag_ids) if int(i) not in known]


def tag_ids_for(repo: HandBookmarkRepository, names: Iterable[str]) -> list[int]:
    """The ids of the tags called ``names``; an unknown name is an error, not a skipped tag."""
    from fpdb_3_legacy.hand_bookmarks import normalize_tag_name

    by_key = {normalize_tag_name(tag.name)[1]: tag.id for tag in repo.list_tags()}
    ids = []
    for name in names:
        key = normalize_tag_name(name)[1]
        if key not in by_key:
            raise ValueError(f"No tag named {name!r}")
        ids.append(by_key[key])
    return ids
