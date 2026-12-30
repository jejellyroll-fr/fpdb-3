"""A selected cash calendar day opens the real filtered hand viewer (#1757)."""

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from fpdb_3_legacy import period_results, results_calendar
from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

COLORS = {
    "background": "#101418", "foreground": "#e2e8f0", "grid": "#475569",
    "line_up": "#22c55e", "line_down": "#f43f5e", "line_showdown": "#00a2ff",
    "line_nonshowdown": "#f43f5e", "line_ev": "#ff9f43", "line_hands": "#22c55e",
}


def test_calendar_day_opens_only_its_hands_in_the_viewer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    source = Path(__file__).resolve().parents[1] / "fixtures/hands/pokerstars/holdem/cash_nl_6max.txt"
    original = source.read_text()
    for offset in range(3):
        text = original.replace("1234567890", str(1234567890 + offset))
        if offset == 2:
            text = text.replace("2023/10/27", "2023/10/28")
        path = tmp_path / f"cash-{offset}.txt"
        path.write_text(text)
        importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 3
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    ids = [row[0] for row in cursor.fetchall()]
    cursor.execute("SELECT id FROM Players WHERE name='Player1'")
    (hero_id,) = cursor.fetchone()

    with patch("fpdb_3_legacy.Database.Database", return_value=fresh_db):
        viewer = GuiHandViewer(legacy_config, fresh_db.sql, None)
        owner = SimpleNamespace(threads=[viewer], tab_hand_viewer=lambda _arg: None)
        calendar = results_calendar.ResultsCalendar(legacy_config, fresh_db.sql, owner, COLORS)
    qtbot.addWidget(viewer)
    qtbot.addWidget(calendar)
    rows = [
        (ids[0], datetime(2023, 10, 27, 12), 100, None, False, 100, "USD", hero_id),
        (ids[1], datetime(2023, 10, 27, 13), -100, None, False, 100, "USD", hero_id),
        (ids[2], datetime(2023, 10, 28, 12), 100, None, False, 100, "USD", hero_id),
    ]
    results = period_results.build_results(rows)
    calendar._loaded(calendar._generation, results, {hero_id: "Player1"})
    calendar.select_period(period_results.DAY, results.days[0])
    calendar.review_hands()
    assert set(viewer.all_handids) == set(ids[:2])
    assert viewer.sent_heroes == {hand_id: "Player1" for hand_id in ids[:2]}
    assert viewer._external_hand_selection

    assert viewer.sort_hands("Net", descending=True)
    assert viewer._select_hand_row(ids[1])
    pane = viewer.hand_list_pane
    pane.toggle.setChecked(True)
    assert pane.preview.hand_id == ids[1] and pane.preview.model is not None
    flop = next(i for i, state in enumerate(pane.preview.model.states) if state.street == "FLOP")
    pane.preview._go(flop)
    board = list(pane.preview.model.states[flop].board)
    assert board
    order = viewer.displayed_hand_ids()
    pane.preview.open.click()
    replay = viewer.replayer
    qtbot.addWidget(replay)
    assert replay.shared_hand_id == ids[1]
    replay.history_seek(flop)
    assert list(replay.states[flop].board) == board
    replay.close()
    assert viewer.displayed_hand_ids() == order
    assert pane._target()[0] == ids[1] and pane.preview.step == flop
    assert calendar.selected == (period_results.DAY, results.days[0])
