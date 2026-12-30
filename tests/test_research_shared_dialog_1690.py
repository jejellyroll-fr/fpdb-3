"""Qt integration for the post-session shared-history viewer."""

import os
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.research_shared_dialog import shared_view_filters
from tests.test_research_shared_history_1690 import _check_imported


def test_shared_filters_are_explicit():
    assert shared_view_filters({"game": ["holdem"], "limit": ["nl"], "position": ["BU"]}) == {"position": ["BU"]}
    with pytest.raises(ValueError, match="cash NLHE"):
        shared_view_filters({"game": ["omahahi"]})
    with pytest.raises(ValueError, match="unsupported"):
        shared_view_filters({"primary_situation": ["open"]})


@pytest.mark.qt
@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)])
def test_shared_dialog_real_import_and_replay(importer, fresh_db, tmp_path, legacy_config, qtbot, size):  # noqa: PLR0915
    from fpdb_3_legacy import Configuration
    from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser

    _check_imported(importer, fresh_db, tmp_path)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    ids = [row[0] for row in cursor.fetchall()]
    cursor.close()
    legacy_config.graphics_path = Configuration.GRAPHICS_PATH
    legacy_config.ui.deck_type = "simple"
    legacy_config.ui.card_back = "back03"
    browser = GuiResearchBrowser(legacy_config, fresh_db.sql, MagicMock(), db=fresh_db)
    qtbot.addWidget(browser)
    browser.resize(*size)
    browser.show()
    if output := os.environ.get("FPDB_SHARED_SCREENSHOT"):
        qtbot.wait(100)
        assert browser.grab().save(f"{output}-{size[0]}-before.png")
    browser.shared_history_button.click()
    dialog = browser._shared_history_dialog
    assert dialog is not None
    if size[0] == 1280:
        dialog.resize(700, 480)
    dialog.hand_edit.setText(str(ids[-1]))
    dialog.load_button.click()
    qtbot.waitUntil(lambda: dialog._context is not None, timeout=10000)
    assert dialog.hero.findText("Hero") >= 0 and dialog.opponent.findText("Player1") >= 0
    dialog.hero.setCurrentIndex(dialog.hero.findText("Hero"))
    dialog.opponent.setCurrentIndex(dialog.opponent.findText("Player1"))
    assert not dialog.run_button.isEnabled()
    dialog.verified.setChecked(True)
    dialog.run_button.click()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 2, timeout=10000)
    assert "2 shared hands" in dialog.summary.text()
    dialog.table.selectRow(0)
    assert dialog.open_button.isEnabled()
    if output := os.environ.get("FPDB_SHARED_SCREENSHOT"):
        qtbot.wait(100)
        assert dialog.grab().save(f"{output}-{size[0]}-after.png")
    action = dialog._rows[0].first_action_no
    dialog.open_button.click()
    assert browser.replayers
    replay = browser.replayers[-1]
    assert replay.replay_context().next_action.action_no == action
    assert replay.replay_context().next_action.actor == "Hero"
    replay.close()
    assert not browser._open_in_replayer([dialog._rows[0].hand_id],
                                       shared_decision=("Hero", action, "folds"))
    dialog.sample_window.setCurrentIndex(1)
    assert dialog.table.rowCount() == 0 and not dialog.open_button.isEnabled()
    dialog.hand_edit.setText("invalid")
    dialog.load_button.click()
    assert "positive" in dialog.summary.text()
    dialog.close()
    browser.close()
