"""Applied study filters remain stable while editing or resizing."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel

pytestmark = pytest.mark.qt


@pytest.mark.parametrize(("study_id", "game", "tournament"), [
    ("srp_pfr_ip_flop", "holdem", False),
    ("mtt_preflop_rfi", "holdem", True),
    ("plo_river_srp_bb_facing_barrel", "omahahi", False),
])
def test_apply_is_atomic_for_preview_and_panels(qtbot, tmp_path, study_id, game, tournament):
    explorer = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData(game))
    explorer.format_combo.setCurrentIndex(explorer.format_combo.findData(tournament))
    assert explorer.study_rows.select_id(study_id)
    explorer.subject_combo.setCurrentIndex(explorer.subject_combo.findData(False))
    explorer.player_edit.setText("Alice")
    explorer.stake_min_edit.setText("0")
    explorer.stake_max_edit.setText("2,5")
    explorer.date_from_edit.setText("2024-02-29")
    explorer.date_to_edit.setText("2024-03-01")
    assert not explorer.open_button.isEnabled()
    explorer.apply_filters_button.click()
    applied = explorer._preview_selection()
    expected = {"hero": False, "player": "Alice", "stake_bb": [0, 2.5],
                "date_from": "2024-02-29", "date_to": "2024-03-01 23:59:59"}
    for key, value in expected.items():
        assert applied.effective_filters[key] == value
    dashboard = StudyDashboardModel(applied)
    for panel_id in dashboard.panel_ids():
        panel = dashboard.panel(panel_id)
        if panel.available:
            for key, value in expected.items():
                if key != "hero":
                    assert panel.query.filters[key] == value
    explorer.stake_min_edit.setText("NaN")
    explorer.resize(650, 400)
    explorer.apply_filters_button.click()
    assert explorer.context_error.text()
    assert explorer._preview_selection().effective_filters == applied.effective_filters
    explorer.detail.panels.setCurrentRow(0)
    assert not explorer.open_button.isEnabled()
    explorer._open_selected()
    assert not explorer.model.history.recent
    explorer.cancel_filters_button.click()
    assert explorer.stake_min_edit.text() == "0"
    assert explorer.open_button.isEnabled()
    explorer._remove_filter("stake_bb")
    assert "stake_bb" not in explorer._context_filters()
    assert explorer._context_filters()["hero"] is False
    explorer.reset_filters_button.click()
    assert "hero" not in explorer._context_filters()


def test_keyboard_apply_and_remove(qtbot, tmp_path):
    explorer = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    explorer.advanced_fields.set_expanded(True)
    explorer.show()
    explorer.stake_min_edit.setText("3")
    explorer.apply_filters_button.setFocus()
    qtbot.keyClick(explorer.apply_filters_button, Qt.Key.Key_Space)
    assert explorer._context_filters()["stake_bb"] == [3, None]
    explorer.remove_filter_menu.actions()[0].trigger()
    assert "stake_bb" not in explorer._context_filters()


def test_known_hero_conflict_keeps_previous_context(qtbot, tmp_path):
    config = SimpleNamespace(supported_sites={"site": SimpleNamespace(screen_name="Alice")})
    explorer = GuiStudyExplorer(config=config, state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    explorer.subject_combo.setCurrentIndex(explorer.subject_combo.findData(False))
    explorer.player_edit.setText("alice")
    explorer.apply_filters_button.click()
    assert explorer.context_error.text()
    assert explorer.context_editor.applied.filters() == {}
    explorer.player_edit.setText("Bob")
    explorer.apply_filters_button.click()
    assert explorer.context_editor.applied.filters() == {"hero": False, "player": "Bob"}
