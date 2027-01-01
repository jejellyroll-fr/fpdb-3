"""A tournament results page opens a scoped hand preview and full replay."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QMainWindow, QTabWidget

from fpdb_3_legacy.GuiTourneyPlayerStats import GuiTourneyPlayerStats

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.threads = []
        self.tabs = QTabWidget(self)
        self.setCentralWidget(self.tabs)

    def add_and_display_tab(self, widget, title):
        self.tabs.addTab(widget, title)
        self.tabs.setCurrentWidget(widget)


def test_tournament_results_open_only_selected_tournament_and_return(
    qtbot, importer, fresh_db, legacy_config
):
    root = Path(__file__).resolve().parents[1] / "fixtures/hands/pokerstars/holdem"
    for name in ("tournament_pko.txt", "tournament_ko.txt"):
        importer.addImportFile(str(root / name), "PokerStars")
    assert importer.runImport()[0] == 2
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, tourneyId FROM Hands ORDER BY id")
    rows = cursor.fetchall()
    assert len(rows) == 2 and rows[0][1] != rows[1][1]
    hand_id, tourney_id = rows[0]
    fresh_db.rollback()

    window = Window()
    qtbot.addWidget(window)
    stats = GuiTourneyPlayerStats(legacy_config, fresh_db, fresh_db.sql, window)
    window.add_and_display_tab(stats, "Tournament results")
    stats._open_tourney_hands(tourney_id, "selected")
    viewer = window.threads[-1]
    assert window.tabs.currentWidget() is viewer
    assert viewer.displayed_hand_ids() == [hand_id]

    pane = viewer.hand_list_pane
    pane.toggle.setChecked(True)
    viewer._select_hand_row(hand_id)
    preview = pane.preview
    assert preview.hand_id == hand_id and preview.model is not None
    flop = next(i for i, state in enumerate(preview.model.states) if state.street == "FLOP")
    preview._go(flop)
    board = list(preview.model.states[flop].board)
    assert board
    preview.open.click()
    replay = viewer.replayer
    qtbot.addWidget(replay)
    assert replay.shared_hand_id == hand_id
    assert replay.stateSlider.value() == flop
    assert list(replay.states[flop].board) == board
    replay.close()
    assert preview.hand_id == hand_id and preview.step == flop
    window.tabs.setCurrentWidget(stats)
    assert window.tabs.currentWidget() is stats
    window.tabs.setCurrentWidget(viewer)
    assert viewer.displayed_hand_ids() == [hand_id]
    viewer.db.disconnect()
