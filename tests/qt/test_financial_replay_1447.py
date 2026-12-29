"""Render imported native financial controls in the offscreen Qt replayer."""

from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from test_ipoker_run_it_twice import RIT_FILE

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

WPN = (
    Path(__file__).resolve().parents[2]
    / "regression-test-files/cash/Winning/Flop/PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
)


@pytest.mark.parametrize("room", ["WinningPoker", "iPoker"])
@pytest.mark.parametrize("rebuilt", [False, True])
def test_native_financial_controls_render_in_replayer(qtbot, tmp_path, room, rebuilt):
    if room == "WinningPoker":
        source, filename = WPN.read_text(encoding="utf-8"), "HH20161002 G741631166.txt"
        expected = {"Player0": Decimal("198.50"), "Player1": Decimal("238.50")}
    else:
        source, filename = RIT_FILE, "session.xml"
        expected = {"opp_seat3": Decimal("456.87"), "opp_seat5": Decimal("456.87")}
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(path), room)
        assert importer.runImport()[0] == 1
    finally:
        importer.close()
    db = Database(config)
    try:
        if rebuilt:
            db.rebuild_cache(None, None, "HudCache")
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        widget = GuiReplayer(config, db.sql, MagicMock(), [hand_id], db=db)
        qtbot.addWidget(widget)
        widget.show()
        widget.play_hand(0)
        assert widget.replay_model is not None
        assert {name: widget.replay_model.hand.collectees[name] for name in expected} == expected
        first = widget.canvas.grab().toImage()
        widget.stateSlider.setValue(widget.stateSlider.maximum())
        last = widget.canvas.grab().toImage()
        assert not first.isNull() and not last.isNull() and first != last
        widget.history_clicked()
        dialog = widget.history_dialog
        assert dialog is not None
        entries = [dialog.list.item(row).text() for row in range(dialog.list.count())]
        assert all(
            any(name in entry and str(amount) in entry for entry in entries) for name, amount in expected.items()
        )
        if room == "iPoker":
            board = widget.replay_model.hand.board
            assert (board["FLOP"], board["TURN"], board["RIVER1"], board["RIVER2"]) == (
                ["6s", "3h", "Tc"],
                ["Jh"],
                ["2s"],
                ["Kh"],
            )
    finally:
        db.close_connection()
