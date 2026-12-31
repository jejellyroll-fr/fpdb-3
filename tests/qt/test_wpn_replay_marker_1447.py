"""Preserve the source's disconnected all-in through SQL and replay."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.replay_history import replay_history_entries
from fpdb_3_legacy.replay_render import _wpn_disconnected_marker
from tests.helpers.analytics_golden import build_config

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

SOURCE = (
    Path(__file__).resolve().parents[2]
    / "regression-test-files/cash/Winning/Flop"
    / "PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
)


def test_only_the_proven_wpn_zero_debit_is_a_marker():
    hand = SimpleNamespace(sitename="WinningPoker", actionStreets=["BLINDSANTES", "PREFLOP", "FLOP"])
    persisted = {17: (1, "Player0")}
    assert _wpn_disconnected_marker(hand, ("Player0", "calls", Decimal(0)), "FLOP", 17, persisted)
    assert not _wpn_disconnected_marker(hand, ("Player0", "calls", Decimal(40), True), "FLOP", 17, persisted)
    assert not _wpn_disconnected_marker(hand, ("Player0", "calls", Decimal(0)), "FLOP", 16, persisted)
    assert not _wpn_disconnected_marker(hand, ("Player1", "calls", Decimal(0)), "FLOP", 17, persisted)
    hand.sitename = "PokerStars"
    assert not _wpn_disconnected_marker(hand, ("Player0", "calls", Decimal(0), True), "FLOP", 17, persisted)
    hand.sitename = "WinningPoker"
    hand.wpnDisconnectedPlayers = {"Player0"}
    assert _wpn_disconnected_marker(hand, ("Player0", "calls", Decimal(0), True), "FLOP", 17, {})


@pytest.mark.parametrize("rebuilt", [False, True])
def test_disconnected_allin_is_not_a_zero_chip_call(qtbot, tmp_path, rebuilt):
    source = tmp_path / "HH20161002 G741631166.txt"
    source.write_bytes(SOURCE.read_bytes())
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(source), "WinningPoker")
        assert importer.runImport()[0] == 1
    finally:
        importer.close()
    db = Database(config)
    try:
        if rebuilt:
            db.rebuild_cache(None, None, "HudCache")
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        [(action_no, amount, all_in)] = db.connection.execute(
            "SELECT actionNo, amount, allIn FROM HandsActions WHERE handId=? AND actionId=6 AND allIn=1", (hand_id,)
        ).fetchall()
        assert (amount, all_in) == (0, 1)
        widget = GuiReplayer(config, db.sql, MagicMock(), [hand_id], db=db)
        qtbot.addWidget(widget)
        widget.play_hand(0)
        model = widget.replay_model
        assert model is not None
        entries = [entry for entry in replay_history_entries(model.states, "USD") if entry.player == "Player0"]
        assert [entry.amount for entry in entries if entry.action == "calls"] == [Decimal(40), Decimal(40)]
        [marker] = [entry for entry in entries if entry.action == "all-in"]
        assert marker.allin and marker.amount is None
        assert model.steps[marker.index].actions_applied == action_no
        assert model.steps[marker.index].action == "calls"
        assert model.states[marker.index].players["Player0"].allin
        assert (
            model.states[marker.index].players["Player0"].stack
            == model.states[marker.index - 1].players["Player0"].stack
        )
        assert len(model.steps) == len(model.states)
        assert any(step.action == "calls" and step.actor == "Player0" for step in model.steps)
    finally:
        db.close_connection()
