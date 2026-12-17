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


def test_folding_the_pane_away_takes_the_list_with_it(qtbot, replayer) -> None:
    pane = replayer.review_pane
    pane.toggle.setChecked(True)
    pane.tags_picker.show_popup()
    qtbot.waitExposed(pane.tags_picker.view().window())

    pane.toggle.setChecked(False)

    assert not pane.tags_picker.popup_open
