"""Discovery restoration never opens studies or persists private inputs."""

import json

import pytest

from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
from fpdb_3_legacy.research_studies import StudyRegistry, builtin_studies
from fpdb_3_legacy.research_study_preferences import DiscoveryPreferences, StudyDiscoveryPreferences

pytestmark = pytest.mark.qt


def explorer(qtbot, path):
    widget = GuiStudyExplorer(state_path=path)
    qtbot.addWidget(widget)
    return widget


def test_restart_reset_and_private_inputs(qtbot, tmp_path):
    path = tmp_path / "profile-one" / "history.json"
    first = explorer(qtbot, path)
    first.game_combo.setCurrentIndex(first.game_combo.findData("holdem"))
    first.format_combo.setCurrentIndex(first.format_combo.findData(False))
    first.search_edit.setText("PRIVATE_SEARCH_MARKER")
    first.player_edit.setText("PRIVATE_PLAYER_MARKER")
    first.date_from_edit.setText("2024-01-01")
    first.apply_filters_button.click()
    first.model.toggle_favorite("preflop_rfi")
    history = path.read_bytes()
    payload = json.loads(first.discovery.path.read_text())
    assert payload == {"version": 1, "game": "holdem", "tournament": False, "mode": "browse"}
    assert "PRIVATE" not in first.discovery.path.read_text()
    restored = explorer(qtbot, path)
    assert restored._game() == "holdem" and restored._tournament() is False
    assert restored.search_edit.text() == restored.player_edit.text() == restored.date_from_edit.text() == ""
    assert not restored.context_editor.applied.filters()
    assert not restored.model.history.recent
    assert restored.model.history.favorites == ["preflop_rfi"]
    assert path.read_bytes() == history
    other = explorer(qtbot, tmp_path / "profile-two" / "history.json")
    assert other._game() is None and other._tournament() is None
    restored.reset_discovery_action.trigger()
    assert restored._game() is None and restored._tournament() is None
    assert path.read_bytes() == history
    assert explorer(qtbot, path)._game() is None


def test_unavailable_scope_and_guided_are_explained_without_rewrite(qtbot, tmp_path):
    path = tmp_path / "history.json"
    prefs = path.with_suffix(".discovery.json")
    store = StudyDiscoveryPreferences(prefs, games=("removed",))
    assert store.save(DiscoveryPreferences("removed", True, "guided"))
    original = prefs.read_bytes()
    widget = explorer(qtbot, path)
    assert widget._game() is None and widget._tournament() is None
    assert "no longer available" in widget.discovery_notice.text()
    assert "Guided" in widget.discovery_notice.text()
    assert prefs.read_bytes() == original
    assert not path.exists()


def test_read_only_and_future_files_are_preserved(qtbot, tmp_path):
    path = tmp_path / "history.json"
    prefs = path.with_suffix(".discovery.json")
    prefs.write_text('{"version": 99, "future": true}')
    original = prefs.read_bytes()
    widget = explorer(qtbot, path)
    assert "newer version" in widget.discovery_notice.text()
    widget.game_combo.setCurrentIndex(widget.game_combo.findData("holdem"))
    assert "could not be saved" in widget.discovery_notice.text()
    widget.reset_discovery_action.trigger()
    assert prefs.read_bytes() == original


def test_removed_pack_and_incompatible_format_do_not_open_a_study(qtbot, tmp_path):
    path = tmp_path / "history.json"
    prefs = path.with_suffix(".discovery.json")
    store = StudyDiscoveryPreferences(prefs, games=("omahahi",))
    assert store.save(DiscoveryPreferences("omahahi", True))
    study = builtin_studies().get("plo_river_srp_bb_facing_barrel")
    widget = GuiStudyExplorer(registry=StudyRegistry((study,)), state_path=path)
    qtbot.addWidget(widget)
    assert widget._game() == "omahahi" and widget._tournament() is None
    assert "unavailable" in widget.discovery_notice.text()
    assert not widget.model.history.recent and not path.exists()


def test_compact_toolbar_keeps_search_usable(qtbot, tmp_path):
    widget = explorer(qtbot, tmp_path / "history.json")
    widget.resize(705, 920)
    widget.show()
    qtbot.waitUntil(lambda: widget.search_edit.width() > 400)
    assert widget.discovery_button.isVisibleTo(widget)
    widget.resize(1440, 900)
    qtbot.waitUntil(lambda: not widget._toolbar_compact)
