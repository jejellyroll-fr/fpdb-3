"""Recent hands of each HUD table, and the menu that bookmarks one (#973, #978)."""

from __future__ import annotations

import pytest

from fpdb_3_legacy import hud_bookmark_worker
from fpdb_3_legacy.hud_hand_bookmark import HudBookmarkTarget
from fpdb_3_legacy.hud_recent_hands import MAX_RECENT, RecentHands
from tests.test_hud_menu_teardown import (  # noqa: F401  # pylint: disable=unused-import
    _button,
    _Parent,
    _popped_menu,
    _qapp,
    slot_errors,
)


def test_each_table_keeps_its_own_newest_first_history() -> None:
    recent = RecentHands()
    for hand, table in ((1, "A"), (2, "B"), (3, "A"), (4, "B")):
        recent.record(table, str(hand), when=float(hand))

    assert [e.hand_id for e in recent.entries("A")] == [3, 1]
    assert [e.hand_id for e in recent.entries("B")] == [4, 2]
    assert not recent.entries("C")


def test_overlapping_room_numbers_in_two_tables_stay_apart() -> None:
    recent = RecentHands()
    recent.record("A", "10")
    recent.record("B", "10")  # the same id on another table is that table's own entry
    assert [e.table_key for e in (*recent.entries("A"), *recent.entries("B"))] == ["A", "B"]


def test_duplicates_bad_ids_and_fast_fold_are_not_recorded() -> None:
    recent = RecentHands()
    assert recent.record("A", "5")
    assert not recent.record("A", "5")  # a duplicate delivery
    assert not recent.record("A", "abc") and not recent.record("A", "0") and not recent.record("", "7")
    assert not recent.record("A", "6", fast_fold=True)
    assert [e.hand_id for e in recent.entries("A")] == [5]


def test_the_history_is_bounded_and_can_be_forgotten() -> None:
    recent = RecentHands()
    for hand in range(1, MAX_RECENT + 6):
        recent.record("A", str(hand))
    entries = recent.entries("A")
    assert len(entries) == MAX_RECENT and entries[0].hand_id == MAX_RECENT + 5
    recent.forget("A")
    assert not recent.entries("A")


def test_an_entry_names_exactly_its_own_hand() -> None:
    recent = RecentHands()
    recent.record("A", "9", when=1.0)
    (entry,) = recent.entries("A")
    recent.record("A", "10")  # a later hand cannot change what the entry targets
    assert entry.target("PokerStars") == HudBookmarkTarget("A", 9, "PokerStars")


@pytest.mark.qt
def test_the_menu_bookmarks_the_clicked_entry_not_the_latest(monkeypatch, slot_errors) -> None:  # noqa: F811
    started: list[HudBookmarkTarget] = []
    monkeypatch.setattr(hud_bookmark_worker, "start_bookmark", lambda _c, target, _cb, **_k: started.append(target))
    recent = RecentHands()
    for hand in (11, 12, 13):
        recent.record("table A", str(hand))
    recent.record("table B", "99")
    parent = _Parent()
    parent.hud.table.key = "table A"
    parent.hud.table.site = "PokerStars"
    parent.hud.parent._recent_hands = recent
    menu = _popped_menu(parent)

    menu._fill_recent_menu()
    labels = [a.text() for a in menu.recent_menu.actions()]
    assert [label.rsplit(" ", 1)[-1] for label in labels] == ["13", "12", "11"]
    recent.record("table A", "14")  # arrives while the menu is open
    menu.recent_menu.actions()[1].trigger()

    assert slot_errors == []
    assert started == [HudBookmarkTarget("table A", 12, "PokerStars")]
    assert not menu.recent_button.isEnabled()  # no second write while this one runs
    menu.close()


@pytest.mark.qt
def test_a_table_without_history_says_so(slot_errors) -> None:  # noqa: F811  # pylint: disable=unused-argument
    parent = _Parent()
    parent.hud.table.key = "table A"
    parent.hud.table.site = "PokerStars"
    parent.hud.parent._recent_hands = RecentHands()
    menu = _popped_menu(parent)
    menu._fill_recent_menu()
    (action,) = menu.recent_menu.actions()
    assert action.text() == "No recent hand for this table" and not action.isEnabled()
    menu.close()
