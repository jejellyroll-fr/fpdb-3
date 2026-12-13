"""The table menu's "Mark last hand" action (#973, #975)."""

from __future__ import annotations

import os
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import hud_bookmark_worker, hud_room_policy
from fpdb_3_legacy.hud_hand_bookmark import BookmarkResult, HudBookmarkOutcome, HudBookmarkTarget
from tests.test_hud_menu_teardown import _button, _Parent, _popped_menu

pytestmark = pytest.mark.qt


@pytest.fixture(scope="module", autouse=True)
def _application():
    # Read when the application is created, so these menus stay off a developer's screen.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def slot_errors(monkeypatch):
    """Collect what Qt would otherwise swallow from a slot."""
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda _type, value, _tb: errors.append(value))
    return errors


def _parent(hands: dict[str, str], site: str = "PokerStars"):
    parent = _Parent()
    parent.hud.table.key = "table A"
    parent.hud.table.site = site
    parent.hud.parent._last_processed_hands = hands
    return parent


@pytest.fixture
def started(monkeypatch):
    calls: list[tuple[HudBookmarkTarget, object]] = []
    monkeypatch.setattr(
        hud_bookmark_worker,
        "start_bookmark",
        lambda _config, target, on_outcome, **_kw: calls.append((target, on_outcome)),
    )
    return calls


def test_the_click_freezes_the_hand_of_its_own_table(started, slot_errors) -> None:
    hands = {"table A": "11", "table B": "22"}
    menu = _popped_menu(_parent(hands))
    button = _button(menu, "Mark last hand")

    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    hands["table A"] = "33"  # the next hand lands before the worker runs

    assert slot_errors == []
    assert [t for t, _ in started] == [HudBookmarkTarget("table A", 11, "PokerStars")]
    assert not button.isEnabled()  # no double submit while it is saving
    menu.close()


def test_success_is_shown_only_when_the_worker_reports_it(started, slot_errors) -> None:
    menu = _popped_menu(_parent({"table A": "11"}))
    QTest.mouseClick(_button(menu, "Mark last hand"), Qt.MouseButton.LeftButton)
    assert "bookmarked" not in menu.bookmark_feedback.text()

    _target, on_outcome = started[0]
    on_outcome(HudBookmarkOutcome(BookmarkResult.FAILED, "table A", 11, "disk full"))
    assert "nothing was saved" in menu.bookmark_feedback.text()
    assert menu.bookmark_button.isEnabled()

    on_outcome(HudBookmarkOutcome(BookmarkResult.MARKED, "table A", 11))
    assert menu.bookmark_feedback.text() == "Hand 11 bookmarked"
    assert slot_errors == []
    menu.close()


def test_without_a_completed_hand_nothing_is_started(started) -> None:
    menu = _popped_menu(_parent({}))
    QTest.mouseClick(_button(menu, "Mark last hand"), Qt.MouseButton.LeftButton)
    assert started == []
    assert menu.bookmark_feedback.text() == "No completed hand to bookmark yet"
    menu.close()


def test_a_room_that_rules_it_out_disables_the_control(started, monkeypatch) -> None:
    monkeypatch.setitem(hud_room_policy.NO_LIVE_BOOKMARK, "pokerstars", "not allowed here")
    menu = _popped_menu(_parent({"table A": "11"}))
    button = _button(menu, "Mark last hand")
    assert not button.isEnabled()
    assert button.toolTip() == "not allowed here"
    assert started == []
    menu.close()


def test_a_closed_menu_ignores_a_late_outcome(started) -> None:
    menu = _popped_menu(_parent({"table A": "11"}))
    QTest.mouseClick(_button(menu, "Mark last hand"), Qt.MouseButton.LeftButton)
    _target, on_outcome = started[0]
    menu.close()
    menu.deleteLater()
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    on_outcome(HudBookmarkOutcome(BookmarkResult.MARKED, "table A", 11))  # must not raise
