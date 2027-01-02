"""The replayer beside the Tournament Viewer when a mixed tournament changes game (#1116).

The next hand of a HORSE tournament can be another game: the board goes, the streets
are named otherwise and every seat holds more cards. The window is half of a full-HD
screen, the viewer has the other half and follows the hand.
"""

# pylint: disable=protected-access  # the hand the window is drawing is what is tested

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer
from tests.qt.test_replayer_autoplay import _table_viewer
from tests.qt.test_replayer_control_rows_fit import _squeezed
from tools.replayer_certification import hands

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

HALF_SCREEN = (960, 1040)
#: The last hand of Omaha Hi/Lo and the first of Razz, by their number on the site.
OMAHA, RAZZ = 8008, 8009


@pytest.fixture
def pair(qtbot, importer, fresh_db, legacy_config, tmp_path):
    """The replayer on the two hands, and a viewer's table that lists them."""
    history = tmp_path / "mixed.txt"
    history.write_text("\n\n".join(hands.mixed_tournament()), encoding="utf-8")
    importer.addImportFile(str(history), "PokerStars")
    assert importer.runImport()[0] == 20
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT siteHandNo, id FROM Hands")
    ids = {int(number): hand for number, hand in cursor.fetchall()}

    viewer = _table_viewer(QApplication.instance(), rows=2)
    for row, number in enumerate((OMAHA, RAZZ)):
        viewer.model.item(row, viewer.colnum["HandId"]).setText(str(ids[number]))
    viewer.all_handids = [ids[OMAHA], ids[RAZZ]]
    qtbot.addWidget(viewer.view)
    replayer = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [ids[OMAHA], ids[RAZZ]], db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.hand_changed.connect(lambda hand: TourHandViewer._select_hand_row(viewer, hand))
    replayer.resize(*HALF_SCREEN)
    replayer.play_hand(0)
    replayer.show()
    QApplication.processEvents()
    yield replayer, viewer
    replayer.close()


def _last_action(replayer: GuiReplayer):
    """The table as the last action left it, before any showdown."""
    replayer.stateSlider.setValue(replayer.stateSlider.maximum() - 1)
    QApplication.processEvents()
    assert not replayer.canvas.grab().isNull()
    return replayer._frame_from_state(replayer.states[replayer._frame_on_screen()])


def _streets(replayer: GuiReplayer) -> list[str]:
    return [button.text() for button in replayer.streetButtons.values() if button.isVisible()]


def _selected_rows(viewer) -> list[int]:
    return [index.row() for index in viewer.view.selectionModel().selectedRows()]


def test_the_table_and_the_viewer_follow_a_change_of_game(pair) -> None:
    replayer, viewer = pair
    before = _last_action(replayer)
    assert (before.category, replayer._felt_game_label()) == ("omahahilo", "Omaha Hi/Lo")
    assert any(before.board.values())
    assert _streets(replayer) == ["Preflop", "Flop", "Turn", "River"]
    assert _selected_rows(viewer) == [0]

    replayer.next_hand_clicked()
    after = _last_action(replayer)

    assert (after.category, replayer._felt_game_label()) == ("razz", "Razz")
    assert not any(after.board.values()), "the board of the Omaha hand is gone"
    assert _streets(replayer) == ["Third", "Fourth", "Fifth", "Sixth", "Seventh"]
    assert _selected_rows(viewer) == [1]
    for player in after.players:
        down, shown = player.holecards[:2], player.holecards[2]
        assert shown not in {"", "0x"}, f"{player.name} has a card up"
        assert (down == ["0x", "0x"]) is (player.name != "alice"), "only the hero's down cards are known"

    assert (replayer.width(), replayer.height()) == HALF_SCREEN
    assert not _squeezed(replayer)
