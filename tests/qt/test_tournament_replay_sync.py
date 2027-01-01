"""Exercise the Viewer/Replayer handoff across mixed-game transitions (#1380)."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QApplication

from fpdb_3_legacy import Hand
from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer
from tests.qt.test_replayer_autoplay import _table_viewer
from tools.replayer_certification.hands import mixed_tournament

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class _Viewer(SimpleNamespace):
    """Weak-referenceable holder for the real viewer methods and table widgets."""

    row_activated = TourHandViewer.row_activated
    _chip_series = TourHandViewer._chip_series
    _show_chip_series = TourHandViewer._show_chip_series
    _close_chip_graph = TourHandViewer._close_chip_graph
    open_chip_graph = TourHandViewer.open_chip_graph
    _open_chip_graph_window = TourHandViewer._open_chip_graph_window
    _chip_graph_closed = TourHandViewer._chip_graph_closed
    _follow_chip_graph = TourHandViewer._follow_chip_graph
    _replay_hand_id = TourHandViewer._replay_hand_id
    displayed_hand_ids = TourHandViewer.displayed_hand_ids
    _select_hand_row = TourHandViewer._select_hand_row


def _mixed_viewer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    history = tmp_path / "mixed.txt"
    history.write_text("\n\n".join(mixed_tournament()), encoding="utf-8")
    importer.addImportFile(str(history), "PokerStars")
    assert importer.runImport()[0] == 20
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT siteHandNo, id FROM Hands ORDER BY siteHandNo")
    ids = {int(number): int(hand) for number, hand in cursor.fetchall()}
    viewer = _Viewer(
        **vars(_table_viewer(QApplication.instance(), rows=20)),
        config=legacy_config,
        sql=fresh_db.sql,
        db=fresh_db,
        main_window=None,
        replayer=None,
        chip_graph_window=None,
        _chip_tourney=None,
        hands={},
        _on_annotations_changed=lambda *_: None,
    )
    qtbot.addWidget(viewer.view)
    viewer.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    for row, (number, hand_id) in enumerate(reversed(list(ids.items()))):
        hand = Hand.hand_factory(hand_id, legacy_config, fresh_db)
        hand.tourneyId = 900000001
        viewer.hands[hand_id] = hand
        viewer.model.item(row, 11).setText(str(hand_id))
        item = viewer.model.item(row, 0)
        item.setText("keep" if 8012 <= number <= 8017 else "omit")
        item.setData(number, Qt.ItemDataRole.UserRole)
    viewer.filterModel.setFilterKeyColumn(0)
    viewer.filterModel.setFilterRegularExpression("^keep$")
    viewer.filterModel.sort(0, Qt.SortOrder.AscendingOrder)
    expected = [ids[n] for n in range(8012, 8018)]
    assert viewer.displayed_hand_ids() == expected
    viewer.row_activated(viewer.filterModel.index(0, 0))
    return viewer, ids, expected


def test_sorted_filtered_mixed_tournament_follows_replay_and_graph(qtbot, importer, fresh_db, legacy_config, tmp_path):
    viewer, ids, expected = _mixed_viewer(qtbot, importer, fresh_db, legacy_config, tmp_path)
    replayer = viewer.replayer
    assert replayer is not None
    qtbot.addWidget(replayer)
    viewer.open_chip_graph()
    graph = viewer.chip_graph_window
    assert graph is not None
    replayer.play_clicked(False)
    replayer.play_clicked(True)
    timer = replayer.playTimer

    def check(number, category):
        hand_id = ids[number]
        QApplication.processEvents()
        assert replayer.current_hand_id() == hand_id
        assert replayer.replay_model.hand.gametype["category"] == category
        rows = viewer.view.selectionModel().selectedRows()
        assert len(rows) == 1
        assert int(viewer.filterModel.index(rows[0].row(), 11).data()) == hand_id
        assert graph.hand_cursor.value() == graph.series.number_for(hand_id)
        assert viewer.displayed_hand_ids() == expected
        assert replayer.playTimer is timer

    check(8012, "razz")
    replayer.next_hand_clicked()
    check(8013, "studhi")
    replayer.prev_hand_clicked()
    check(8012, "razz")
    replayer.resize(640, 480)
    check(8012, "razz")
    replayer.resize(1440, 900)
    check(8012, "razz")
    replayer.resize(960, 1040)
    viewer._replay_hand_id(ids[8013])
    check(8013, "studhi")
    replayer.play_clicked(False)
    for _ in range(4):
        replayer.stateSlider.setValue(replayer.stateSlider.maximum())
        replayer.increment_state()
        replayer.increment_state()
    check(8017, "studhilo")
    replayer.play_clicked(True)
    replayer.select_frame(0)
    check(8017, "studhilo")
    graph.hand_requested.emit(ids[8015])
    check(8015, "studhi")
    graph.close()
    replayer.close()


@pytest.mark.parametrize("width,height", [(960, 1040), (900, 620), (768, 540), (683, 500), (640, 480), (1440, 900)])
def test_mixed_selection_and_transport_survive_half_screen_sizes(
    qtbot, importer, fresh_db, legacy_config, tmp_path, width, height
):
    """Resize a filtered mixed tournament without changing its replay or selection."""
    app = QApplication.instance()
    screen = app.primaryScreen().availableGeometry()
    if app.platformName() == "cocoa" and (width > screen.width() or height > screen.height() - 28):
        pytest.skip(
            f"Requested {width}×{height} exceeds native available area "
            f"{screen.width()}×{screen.height()} including window chrome"
        )
    viewer, ids, expected = _mixed_viewer(qtbot, importer, fresh_db, legacy_config, tmp_path)
    replayer = viewer.replayer
    qtbot.addWidget(replayer)
    viewer.open_chip_graph()
    graph = viewer.chip_graph_window
    try:
        replayer.resize(width, height)
        QApplication.processEvents()
        assert (replayer.width(), replayer.height()) == (width, height)
        assert replayer.canvas.width() >= 560
        assert replayer.canvas.isVisible()
        assert replayer.playPauseButton.isVisible()
        for hand_id in expected[1:]:
            replayer.next_hand_clicked()
            assert replayer.current_hand_id() == hand_id
            selected = viewer.view.selectionModel().selectedRows()
            assert len(selected) == 1
            assert int(viewer.filterModel.index(selected[0].row(), 11).data()) == hand_id
            assert graph.hand_cursor.value() == graph.series.number_for(hand_id)
            assert viewer.displayed_hand_ids() == expected
        assert replayer.current_hand_id() == ids[8017]
        for hand_id in reversed(expected[:-1]):
            replayer.prev_hand_clicked()
            assert replayer.current_hand_id() == hand_id
            assert graph.hand_cursor.value() == graph.series.number_for(hand_id)
    finally:
        graph.close()
        replayer.close()
