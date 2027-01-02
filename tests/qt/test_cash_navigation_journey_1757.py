"""The sorted cash list, inline preview and full replay share the selected frame (#1757)."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from fpdb_3_legacy.GuiHandViewer import GuiHandViewer
from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_tournament_preview_forwards_the_selected_frame():
    viewer, index = MagicMock(spec=TourHandViewer), MagicMock()
    viewer.colnum = {"HandId": 0}
    viewer.replayer = MagicMock()
    index.sibling.return_value.data.return_value = "42"
    viewer._replay_population.return_value = [17, 42]
    viewer.replayer.isVisible.return_value = True
    position = (3, ["step"])
    TourHandViewer.row_activated(viewer, index, preview_position=position)
    viewer.replayer.play_hand.assert_called_once_with(1, preview_position=position)
    assert viewer.replayer.handlist == [17, 42]
    viewer._chip_series.assert_called_once_with(42)


def test_preview_opens_at_the_same_frame_and_keeps_list_selection(
    qtbot, importer, fresh_db, legacy_config, tmp_path
) -> None:
    source = Path(__file__).resolve().parents[1] / "fixtures/hands/pokerstars/holdem/cash_nl_6max.txt"
    original = source.read_text()
    for number in (1234567890, 1234567891):
        path = tmp_path / f"cash-{number}.txt"
        path.write_text(original.replace("1234567890", str(number)))
        importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 2
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    ids = [row[0] for row in cursor.fetchall()]
    assert len(ids) == 2

    with patch("fpdb_3_legacy.Database.Database", return_value=fresh_db):
        viewer = GuiHandViewer(legacy_config, fresh_db.sql, None)
    qtbot.addWidget(viewer)
    assert viewer.reload_hands(ids, heroes={hand_id: "Player1" for hand_id in ids})
    assert viewer.sort_hands("Net", descending=True)
    assert viewer._select_hand_row(ids[1])
    pane = viewer.hand_list_pane
    pane.toggle.setChecked(True)
    preview = pane.preview
    assert preview.hand_id == ids[1] and preview.model is not None
    flop = next(i for i, state in enumerate(preview.model.states) if state.street == "FLOP")
    preview._go(flop)
    assert preview.step == flop
    board = list(preview.model.states[flop].board)
    order = viewer.displayed_hand_ids()
    preview._toggle_play()
    assert preview.timer.isActive()

    preview.open.click()
    replay = viewer.replayer
    qtbot.addWidget(replay)
    assert replay.shared_hand_id == ids[1]
    assert replay.stateSlider.value() == flop
    assert list(replay.states[flop].board) == board
    assert replay.handlist == order
    assert not preview.timer.isActive()
    # An incompatible reconstruction must not seek to an unrelated frame.
    replay.play_hand(order.index(ids[1]), preview_position=(flop, []))
    assert replay.stateSlider.value() == 0
    replay.close()

    assert viewer.displayed_hand_ids() == order
    assert viewer._sort_column == "Net" and viewer._sort_descending
    assert viewer.sent_heroes == {hand_id: "Player1" for hand_id in ids}
    assert preview.hand_id == ids[1] and preview.step == flop
    assert pane._target()[0] == ids[1]
