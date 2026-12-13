"""A bookmark still being written is waited for when the HUD stops (#975)."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock

from fpdb_3_legacy import hud_bookmark_worker
from fpdb_3_legacy.hud_hand_bookmark import HudBookmarkTarget


def _target() -> HudBookmarkTarget:
    return HudBookmarkTarget(table_key="table A", hand_id=42, site_name="PokerStars")


def test_nothing_running_returns_at_once() -> None:
    assert hud_bookmark_worker.wait_for_bookmarks(10)


def test_a_write_in_progress_is_waited_for_then_released() -> None:
    release = threading.Event()
    entered = threading.Event()

    def blocked_database(_config):
        entered.set()
        release.wait(5)
        raise RuntimeError("no database in this test")

    worker = hud_bookmark_worker.start_bookmark(MagicMock(), _target(), lambda _outcome: None, blocked_database)
    try:
        assert entered.wait(5)
        assert not hud_bookmark_worker.wait_for_bookmarks(50)  # still writing: not done in 50 ms
    finally:
        release.set()
        worker.wait(5000)
    assert hud_bookmark_worker.wait_for_bookmarks(5000)
