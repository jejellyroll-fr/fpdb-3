"""Exercise the selected decision and explicit save on a real offscreen Replayer."""

import json
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy import plo4_scenario_dialog as dialog
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.plo4_closing_prefix import extract_closing_prefix
from tests.test_plo4_closing_prefix_1282 import FIXTURES, KEY
from tests.test_plo4_scenario_review_1692 import bundle_for

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_real_replayer_saves_only_after_confirmation(qtbot, importer, fresh_db, legacy_config, tmp_path, monkeypatch):
    source = FIXTURES / "review/plo4_closing_1282.txt"
    importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    hand_id = cursor.fetchone()[0]
    cursor.close()
    replay = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replay)
    replay.play_hand(0)
    assert replay.scenarioButton.isEnabled()
    public = extract_closing_prefix(replay.shared_hand, hero=replay.Heroes, key=KEY).public
    bundle, key = tmp_path / "bundle.json", tmp_path / "key"
    bundle.write_text(json.dumps(bundle_for(public)))
    key.write_bytes(KEY)
    paths = iter((str(bundle), str(key)))
    monkeypatch.setattr(dialog.QFileDialog, "getOpenFileName", lambda *_a: (next(paths), ""))
    monkeypatch.setattr(dialog.QMessageBox, "exec", lambda _self: dialog.QMessageBox.StandardButton.Yes)
    dialog.review_scenario(replay)
    bookmark = replay.review_pane.repo.get(hand_id)
    assert bookmark is not None
    assert "conditional model scenario" in bookmark.note
    assert replay.replay_context().next_action.actor == replay.Heroes
    assert replay.replay_context().next_action.street == "FLOP"
