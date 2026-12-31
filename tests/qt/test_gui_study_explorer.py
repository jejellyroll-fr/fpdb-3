"""Desktop catalog behavior, including scope, history and alternate destinations."""

import pytest

from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
from fpdb_3_legacy.research_studies import builtin_studies

pytestmark = pytest.mark.qt


@pytest.fixture
def explorer(qtbot, tmp_path):
    widget = GuiStudyExplorer(registry=builtin_studies(), state_path=tmp_path / "history.json")
    qtbot.addWidget(widget)
    return widget


def _collection(explorer, key):
    index = next((i for i in range(explorer.navigation_combo.count())
                  if explorer.navigation_combo.itemData(i) == key), -1)
    assert index >= 0
    explorer.navigation_combo.setCurrentIndex(index)


def test_catalog_navigation_and_alias_search(explorer):
    keys = [explorer.navigation_combo.itemData(i) for i in range(explorer.navigation_combo.count())]
    assert {("collection", "all"), ("collection", "favorites"), ("collection", "recent")} <= set(keys)
    assert {("category", "preflop"), ("category", "single-raised")} <= set(keys)
    assert not hasattr(explorer, "metric_combo")
    explorer.search_edit.setText("c-bet")
    hyphenated = [explorer.study_list.item(i).data(256) for i in range(explorer.study_list.count())]
    explorer.search_edit.setText("cbet")
    assert hyphenated
    assert hyphenated == [explorer.study_list.item(i).data(256) for i in range(explorer.study_list.count())]
    explorer.search_edit.clear()
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData("holdem"))
    _collection(explorer, ("category", "three-bet-pot"))
    assert explorer.study_list.count() == 2
    _collection(explorer, ("collection", "all"))
    assert explorer.study_list.count() > 2


@pytest.mark.parametrize("game", ["omahahi", "5_omahahi"])
def test_omaha_scope_and_effective_population(explorer, game):
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData(game))
    listed = [explorer.model.registry.get(str(explorer.study_list.item(i).data(256)))
              for i in range(explorer.study_list.count())]
    assert listed and all(study.game == "omahahi" for study in listed)
    assert ("category", "three-bet-pot") in [
        explorer.navigation_combo.itemData(i) for i in range(explorer.navigation_combo.count())
    ]
    assert explorer.study_rows.select_id("plo_srp_pfr_ip_flop")
    explorer.open_button.click()
    assert explorer.opened_selection.available
    assert explorer.opened_selection.effective_filters["game"] == game


def test_checked_river_routes_keep_opposite_roles_and_exclude_plo5(explorer, qtbot):
    studies = (
        ("plo_river_srp_bb_facing_pot_after_checks", "BB", "position",
         "srp_btn_checks_through_bb_checked_btn_bet"),
        ("plo_river_srp_btn_facing_pot_after_checks", "BTN", "seat_role",
         "srp_btn_checks_through_bb_bet"),
    )
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData("omahahi"))
    explorer.format_combo.setCurrentIndex(explorer.format_combo.findData(False))
    explorer.search_edit.setText("PLO4")
    for study_id, role, role_key, line in studies:
        assert explorer.study_rows.select_id(study_id)
        with qtbot.waitSignal(explorer.study_opened, timeout=1000) as signal:
            explorer.open_button.click()
        selection = signal.args[0]
        assert selection.study.id == study_id
        assert selection.effective_filters["game"] == "omahahi"
        assert selection.effective_filters[role_key] == role
        assert selection.effective_filters["action_line"] == line
        assert selection.study.panel("responses").query.resolved()[1]["action_line"] == line
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData("5_omahahi"))
    assert all(not explorer.study_rows.select_id(study_id) for study_id, *_ in studies)


def test_shared_plo_and_game_tokens(explorer):
    values = [explorer.game_combo.itemData(i) for i in range(explorer.game_combo.count())]
    assert {None, "holdem", "omahahi", "5_omahahi"} <= set(values)
    assert "omaha" not in values
    assert explorer.study_rows.select_id("plo_srp_pfr_ip_flop")
    explorer.open_button.click()
    assert explorer.opened_selection.effective_filters["game"] == ["omahahi", "5_omahahi"]


def test_open_preserves_context_and_recent_history(explorer, qtbot, tmp_path):
    assert explorer.study_rows.select_id("srp_pfr_ip_flop")
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData("holdem"))
    explorer.format_combo.setCurrentIndex(explorer.format_combo.findData(False))
    explorer.subject_combo.setCurrentIndex(explorer.subject_combo.findData(True))
    explorer.player_edit.setText("Hero")
    explorer.stake_min_edit.setText("10")
    explorer.date_from_edit.setText("2026-01-01")
    explorer.apply_filters_button.click()
    with qtbot.waitSignal(explorer.study_opened, timeout=1000) as signal:
        explorer.open_button.click()
    selection = signal.args[0]
    assert selection.study.id == "srp_pfr_ip_flop"
    assert selection.effective_filters["hero"] is True
    assert selection.effective_filters["tournament"] is False
    assert selection.effective_filters["player"] == "Hero"
    assert selection.effective_filters["stake_bb"] == [10.0, None]
    assert selection.effective_filters["date_from"] == "2026-01-01"
    restored = GuiStudyExplorer(registry=builtin_studies(), state_path=tmp_path / "history.json")
    qtbot.addWidget(restored)
    _collection(restored, ("collection", "recent"))
    assert restored.study_list.count() == 1
    assert restored.study_rows.selected_id() == selection.study.id


@pytest.mark.parametrize("button,signal", [
    ("advanced_button", "advanced_requested"),
    ("differences_button", "differences_requested"),
    ("longitudinal_button", "longitudinal_requested"),
])
def test_research_destinations_remain_reachable(explorer, qtbot, button, signal):
    with qtbot.waitSignal(getattr(explorer, signal), timeout=1000):
        getattr(explorer, button).click()


def test_selection_and_favorite_do_not_open_or_add_recent(explorer, qtbot, tmp_path):
    with qtbot.assertNotEmitted(explorer.study_opened):
        assert explorer.study_rows.select_id("preflop_rfi")
        explorer._toggle_favorite("preflop_rfi")
    assert not explorer.model.history.recent
    restored = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(restored)
    _collection(restored, ("collection", "favorites"))
    assert restored.study_list.count() == 1
    assert restored.study_rows.selected_id() == "preflop_rfi"
    restored._toggle_favorite("preflop_rfi")
    assert restored.study_list.count() == 0
    assert not restored.empty_label.isHidden() or restored.empty_label.text()
