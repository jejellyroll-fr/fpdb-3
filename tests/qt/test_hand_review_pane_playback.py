"""What the review pane holds still while a list of tags is open (#1083).

The pane's tag picker saves each toggle as it is made, so the hand it names must be
the hand on screen when the list was opened. Autoplay is the one thing that moves
that hand behind the user's back: these cases drive the real replayer to prove the
hold pauses it, that the toggle lands on the hand the picker was opened for, and
that every way of taking the list away releases the hold again.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars"
TWO_HANDS = ("holdem/cash_nl_6max.txt", "holdem/walk.txt")


@pytest.fixture
def hands(importer, fresh_db, tmp_path) -> list[int]:
    """Two different stored hands, so the replayer can move from one to the other."""
    for relative in TWO_HANDS:
        source = FIXTURES / relative
        copy = tmp_path / source.name
        copy.write_bytes(source.read_bytes())
        importer.addImportFile(str(copy), "PokerStars")
    assert importer.runImport()[0] == len(TWO_HANDS)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    return [int(row[0]) for row in cursor.fetchall()]


@pytest.fixture
def replayer(qtbot, hands, fresh_db, legacy_config):
    widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), list(hands), db=fresh_db)
    qtbot.addWidget(widget)
    widget.play_hand(0)
    yield widget
    widget.close()


def test_autoplay_cannot_change_the_hand_under_an_open_tag_picker(qtbot, replayer, hands) -> None:
    first, second = hands
    repo = HandBookmarkRepository(replayer.db)
    pane = replayer.review_pane
    assert pane.hand_id == first
    tag = repo.create_tag("thin value")

    replayer.play_clicked(True)  # autoplay on, as a person would leave it
    assert replayer.playing
    pane.tags_picker.show_popup()
    qtbot.waitExposed(pane.tags_picker.view().window())
    assert pane.tags_picker.popup_open

    # What the play timer does at the end of a hand: the showdown pause, then the next one.
    replayer.stateSlider.setValue(replayer.stateSlider.maximum())
    replayer.increment_state()
    replayer.increment_state()

    assert pane.hand_id == first, "the hand must not change under an open list"
    assert replayer.handidx == 0, "autoplay stayed where the list was opened"
    assert not replayer.playing

    # The toggle therefore lands on the hand the picker was opened for.
    pane._tag_toggled(tag.id, True)  # pylint: disable=protected-access
    assert repo.get(first) is not None and repo.get(first).tags == ("thin value",)
    assert repo.get(second) is None, "the other hand was never touched"


def test_closing_the_list_gives_playback_back(qtbot, replayer) -> None:
    pane = replayer.review_pane
    replayer.play_clicked(True)
    pane.tags_picker.show_popup()
    qtbot.waitExposed(pane.tags_picker.view().window())
    assert not replayer.playing, "the open list paused autoplay"

    pane.tags_picker.close_popup()

    assert not pane.tags_picker.popup_open
    assert replayer.playing, "closing the list resumes what it paused"


def test_another_hand_dismisses_the_list_and_releases_the_hold(qtbot, replayer, hands) -> None:
    first, second = hands
    pane = replayer.review_pane
    seen: list[bool] = []
    pane.busy_changed.connect(seen.append)
    assert pane.hand_id == first
    pane.tags_picker.show_popup()
    qtbot.waitExposed(pane.tags_picker.view().window())

    pane.set_hand(second)

    assert pane.hand_id == second
    assert not pane.tags_picker.popup_open, "a list opened for another hand is closed"
    assert seen == [True, False], "and the hold it took is released"


def test_hiding_the_controls_takes_the_list_with_them(qtbot, replayer) -> None:
    pane = replayer.review_pane
    pane.tags_picker.show_popup()
    qtbot.waitExposed(pane.tags_picker.view().window())

    pane.hide()

    assert not pane.tags_picker.popup_open


def test_autoplay_cannot_change_the_hand_under_an_open_note(qtbot, replayer, hands) -> None:
    """What is typed belongs to the hand on screen: the next hand must not arrive under it."""
    first, second = hands
    repo = HandBookmarkRepository(replayer.db)
    repo.mark(first)
    pane = replayer.review_pane
    pane.refresh()
    replayer.play_clicked(True)
    qtbot.mouseClick(pane.note_button, Qt.MouseButton.LeftButton)
    qtbot.waitExposed(pane.note_popup)
    assert not replayer.playing, "the open editor paused autoplay"

    qtbot.keyClicks(pane.note, "1 2 a")  # each one is a key of the replayer
    assert replayer.handidx == 0 and replayer.speed_multiplier == 1.0
    pane.note_popup.close()

    assert repo.get(first).note == "1 2 a"
    assert repo.get(second) is None
    assert replayer.playing, "leaving the note resumes what it paused"


def test_another_hand_closes_the_note_editor(qtbot, replayer, hands) -> None:
    first, second = hands
    repo = HandBookmarkRepository(replayer.db)
    repo.mark(first)
    pane = replayer.review_pane
    pane.refresh()
    seen: list[bool] = []
    pane.busy_changed.connect(seen.append)
    pane.open_note()
    qtbot.waitExposed(pane.note_popup)
    pane.note.setPlainText("for the first")

    replayer.play_hand(1)

    assert pane.hand_id == second and not pane.note_popup.isVisible()
    assert seen == [True, False]
    assert repo.get(first).note == "for the first" and pane.note.toPlainText() == ""


def test_the_review_controls_take_no_room_from_the_table(qtbot, replayer, hands) -> None:
    """#977: they share the street row, whose height is the one its buttons already had."""
    for size in ((1800, 1080), (900, 620)):
        replayer.resize(*size)
        qtbot.waitUntil(lambda: replayer.review_pane.height() > 0)
        pane = replayer.review_pane
        street = next(iter(replayer.streetButtons.values()))
        assert pane.height() <= street.height()
        assert street.y() <= pane.y() and pane.geometry().bottom() <= street.geometry().bottom()
        assert pane.geometry().right() <= replayer.rect().right()
        assert pane.x() > max(b.geometry().right() for b in replayer.streetButtons.values())
        before = replayer.canvas.height()
        pane.hide()
        replayer.layout().activate()
        assert replayer.canvas.height() == before, "the table is as tall as without them"
        pane.show()
        replayer.layout().activate()


def test_the_streets_stay_centred_whatever_tags_the_hand_carries(qtbot, replayer, hands) -> None:
    replayer.resize(1400, 900)
    repo = HandBookmarkRepository(replayer.db)

    def centre() -> float:
        replayer.layout().activate()
        buttons = list(replayer.streetButtons.values())
        return (buttons[0].x() + buttons[-1].geometry().right()) / 2

    middle = replayer.width() / 2
    assert abs(centre() - middle) <= 2
    for tag in repo.list_tags()[:3]:
        replayer.review_pane._tag_toggled(tag.id, True)  # pylint: disable=protected-access
    qtbot.waitUntil(lambda: abs(centre() - middle) <= 2)


def test_a_focused_icon_keeps_the_key_that_presses_it(qtbot, replayer, hands) -> None:
    """Space plays the hand, except on an icon reached with Tab; a click leaves Space to the replayer."""
    pane = replayer.review_pane
    replayer.activateWindow()
    assert not pane.favorite.hasFocus(), "opening the window must not hand Space to the star"
    qtbot.mouseClick(pane.favorite, Qt.MouseButton.LeftButton)
    assert not pane.favorite.hasFocus() and pane.favorite.isChecked()

    pane.reviewed.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(pane.reviewed.hasFocus)
    qtbot.keyClick(pane.reviewed, Qt.Key.Key_Space)

    assert pane.reviewed.isChecked()
    assert not replayer.playing
