"""Offscreen desktop checks for the OFC point-in-time projection."""

from copy import deepcopy
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QBuffer, QIODevice

from fpdb_3_legacy.GuiReplayer import GuiReplayer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture
def make_replayer(qtbot, legacy_config, fresh_db):
    widgets = []

    def build(entry):
        widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [entry], db=fresh_db)
        qtbot.addWidget(widget)
        widget.play_hand(0)
        widgets.append(widget)
        return widget

    yield build
    for widget in widgets:
        widget.close()


def _entry():
    return {
        "site": "test",
        "hand_id": "ofc-view",
        "game": {"base": "ofc"},
        "ofc_variant": {"variant": "ofcp", "pineapple": True},
        "players": [
            {"name": "alice", "seat_idx": 0, "starting_stack": 0},
            {"name": "bob", "seat_idx": 1, "starting_stack": 0},
        ],
        "ofc_rounds": [
            {"round": 1, "player": "alice", "dealt": ["2c", "3c"], "placed": {"top": ["2c"]}, "discarded": ["3c"]}
        ],
        "ofc_result": {"points_settled": {"alice": 5, "bob": -5}, "collections": [{"player": "alice", "pot": 12}]},
        "steps": [{"placed": {"alice": {"top": ["2c"]}, "bob": {"top": ["4c"]}}}],
    }


def _png(widget):
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    widget.canvas.grab().toImage().save(buffer, "PNG")
    return bytes(buffer.data())


def test_future_results_and_placements_do_not_change_the_deal_or_backward_seek(make_replayer):
    first = _entry()
    second = deepcopy(first)
    second["ofc_rounds"][0]["placed"] = {"bottom": ["3c"]}
    second["ofc_rounds"][0]["discarded"] = ["2c"]
    second["ofc_result"]["points_settled"] = {"alice": -5, "bob": 5}
    second["ofc_result"]["collections"] = [{"player": "bob", "pot": 12}]
    a, b = make_replayer(first), make_replayer(second)
    a.stateSlider.setValue(0)
    b.stateSlider.setValue(0)
    assert a.states[0] == b.states[0]
    assert _png(a) == _png(b)
    assert a.canvas.toolTip() == b.canvas.toolTip()
    assert a.canvas.accessibleDescription() == b.canvas.accessibleDescription()
    assert [button.text() for button in a.streetButtons.values()] == [
        button.text() for button in b.streetButtons.values()
    ]
    description = a.canvas.accessibleDescription()
    assert "pts" not in description
    before = _png(a)
    a.stateSlider.setValue(len(a.states) - 1)
    a.stateSlider.setValue(0)
    assert _png(a) == before
    assert a.canvas.accessibleDescription() == description


def test_settlement_only_keeps_the_attributed_board(make_replayer):
    entry = _entry()
    entry["ofc_rounds"] = []
    replayer = make_replayer(entry)
    assert len(replayer.states) == 1
    assert replayer.states[0].visible_rows["alice"]["top"][0] == "2c"
    assert replayer.states[0].visible_rows["bob"]["top"][0] == "4c"


def test_future_length_is_not_shown_in_the_initial_view(make_replayer):
    short = _entry()
    long = deepcopy(short)
    long["ofc_rounds"].append({"round": 2, "player": "bob", "dealt": ["5c"], "placed": {"top": ["5c"]}})
    a, b = make_replayer(short), make_replayer(long)
    assert len(a.states) != len(b.states)
    assert a.stateSlider.isHidden() and b.stateSlider.isHidden()
    assert not a.streetButtons and not b.streetButtons
    assert _png(a) == _png(b)
    assert a.canvas.accessibleDescription() == b.canvas.accessibleDescription()
    assert a.nextButton.isEnabled() == b.nextButton.isEnabled()


def test_switching_ofc_stud_holdem_and_back(qtbot, legacy_config, fresh_db, importer, tmp_path):
    fixtures = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars"
    ids = []
    for relative in ("stud/7stud.txt", "holdem/cash_nl_6max.txt"):
        copy = tmp_path / relative.replace("/", "_")
        copy.write_bytes((fixtures / relative).read_bytes())
        importer.addImportFile(str(copy), "PokerStars")
        importer.runImport()
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT MAX(id) FROM Hands")
        ids.append(int(cursor.fetchone()[0]))
    entry = _entry()
    widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [entry, *ids, entry], db=fresh_db)
    qtbot.addWidget(widget)
    widget.resize(1200, 800)
    widget.show()
    try:
        widget.play_hand(0)
        qtbot.wait(50)
        assert widget.replay_mode == "ofc"
        initial = _png(widget)
        for index in (1, 2):
            widget.play_hand(index)
            assert widget.replay_mode == "hand"
            assert widget.states
        widget.play_hand(3)
        qtbot.wait(50)
        assert widget.replay_mode == "ofc"
        assert _png(widget) == initial
    finally:
        widget.close()


def test_saved_ofc_opens_in_memory_without_database(qtbot, legacy_config):
    from fpdb_3_legacy.ofc_capture_adapter import adapt_ofc_capture

    hand = adapt_ofc_capture(
        {
            "site": "SwC",
            "hand_id": "42",
            "game": {"base": "ofc"},
            "metadata": {"adapter": "swc_native"},
            "players": [{"name": "a"}],
            "ofc_result": {"scores": {"a": 5}},
        }
    )
    widget = GuiReplayer(legacy_config, None, MagicMock(), [hand])
    qtbot.addWidget(widget)
    try:
        widget.play_hand(0)
        assert widget.db is None
        assert widget.states[-1].scores["a"] == 5
        assert _png(widget)
    finally:
        widget.close()
