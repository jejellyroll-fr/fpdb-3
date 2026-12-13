"""Bookmark the last completed hand of a HUD table (#973, #975).

Qt-free half of the table menu's "Mark last hand" action. Two rules shape it:

* **The hand is fixed when the user clicks.** :func:`capture_target` reads the
  hand the HUD last *applied* for that table and freezes it, with the table key
  and the room, in a :class:`HudBookmarkTarget`. Whatever hand arrives while the
  write is queued, the target keeps naming the one that was on the felt at the
  click: there is no "latest hand" lookup anywhere on the write path, and no
  global last hand.
* **Only a committed hand can be marked.** The HUD learns of a hand once the
  importer has stored it, but the write still checks that the id names a stored
  hand (:class:`HandBookmarkRepository.mark` refuses one that is not) and
  reports success only after the commit, so a bookmark is never left dangling.

The write itself touches the bookmark tables only: no hand, statistic or HUD
cache row changes, and nothing here talks to the poker client.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from fpdb_3_legacy import hud_room_policy
from fpdb_3_legacy.hand_bookmarks import BookmarkError, HandBookmarkRepository
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("hud")


class BookmarkResult(Enum):
    """How a request to bookmark a table's last hand ended."""

    MARKED = "marked"
    ALREADY_MARKED = "already_marked"
    NOT_AVAILABLE = "not_available"  # the room does not allow the live control
    NO_HAND = "no_hand"  # no completed hand is known for the table yet
    NOT_STORED = "not_stored"  # the hand is not (or no longer) in the database
    FAILED = "failed"  # the write failed; nothing was marked


@dataclass(frozen=True)
class HudBookmarkTarget:
    """The hand a click named: immutable, so a later hand cannot replace it."""

    table_key: str
    hand_id: int
    site_name: str


@dataclass(frozen=True)
class HudBookmarkOutcome:
    """What happened, and to which hand, for the table menu to say."""

    result: BookmarkResult
    table_key: str = ""
    hand_id: int | None = None
    detail: str = ""

    @property
    def succeeded(self) -> bool:
        """The hand is bookmarked now (freshly or already)."""
        return self.result in (BookmarkResult.MARKED, BookmarkResult.ALREADY_MARKED)


def unavailable_reason(site_name: str | None) -> str | None:
    """Why the live control is off for ``site_name``, or None when it is available."""
    return hud_room_policy.why_not_bookmark(site_name)


def parse_hand_id(value: Any) -> int | None:
    """The stored hand id behind what the HUD keeps (a string), or None when it is not one."""
    if isinstance(value, bool):
        return None
    try:
        hand_id = int(value)
    except (TypeError, ValueError):
        return None
    return hand_id if hand_id > 0 else None


def capture_target(
    last_processed_hands: dict[str, str],
    table_key: str,
    site_name: str | None,
) -> HudBookmarkTarget | HudBookmarkOutcome:
    """Freeze the hand ``table_key`` shows now, or say why there is none.

    Called on the Qt thread at click time. ``last_processed_hands`` is the HUD's
    per-table record of the hand it applied; only ``table_key``'s own entry is
    read, never another table's or the newest one overall.
    """
    reason = unavailable_reason(site_name)
    if reason is not None:
        return HudBookmarkOutcome(BookmarkResult.NOT_AVAILABLE, table_key, None, reason)
    hand_id = parse_hand_id(last_processed_hands.get(table_key))
    if hand_id is None:
        return HudBookmarkOutcome(BookmarkResult.NO_HAND, table_key)
    return HudBookmarkTarget(table_key, hand_id, str(site_name or ""))


def mark_target(db: Any, target: HudBookmarkTarget) -> HudBookmarkOutcome:
    """Bookmark exactly ``target.hand_id`` through ``db``; idempotent.

    Meant for a worker thread that owns ``db``. Success is reported only once
    the repository has committed.
    """
    repository = HandBookmarkRepository(db)
    try:
        if repository.is_marked(target.hand_id):
            return HudBookmarkOutcome(BookmarkResult.ALREADY_MARKED, target.table_key, target.hand_id)
        repository.mark(target.hand_id)
    except BookmarkError as exc:
        log.info("Hand %s of %s was not bookmarked: %s", target.hand_id, target.table_key, exc)
        return HudBookmarkOutcome(BookmarkResult.NOT_STORED, target.table_key, target.hand_id, str(exc))
    except Exception as exc:  # intentional broad catch: a database error must read as "not marked", never crash the HUD
        log.exception("Bookmarking hand %s of %s failed", target.hand_id, target.table_key)
        return HudBookmarkOutcome(BookmarkResult.FAILED, target.table_key, target.hand_id, str(exc))
    return HudBookmarkOutcome(BookmarkResult.MARKED, target.table_key, target.hand_id)
