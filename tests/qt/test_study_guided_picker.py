"""Guided and browse routes share the same study selections."""

import json

import pytest

from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
from fpdb_3_legacy.research_studies import StudyRegistry, builtin_studies
from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel

pytestmark = pytest.mark.qt


def make_widget(qtbot, path, registry=None):
    widget = GuiStudyExplorer(state_path=path, registry=registry)
    qtbot.addWidget(widget)
    return widget


@pytest.mark.parametrize(("tournament", "question", "study"), [
    (False, "cbet", "srp_pfr_ip_flop"),
    (True, "first-in", "mtt_preflop_rfi"),
])
def test_routes_open_identical_panels_and_queries(qtbot, tmp_path, tournament, question, study):
    widget = make_widget(qtbot, tmp_path / "history.json")
    widget.game_combo.setCurrentIndex(widget.game_combo.findData("holdem"))
    widget.format_combo.setCurrentIndex(widget.format_combo.findData(tournament))
    widget._set_mode("guided")
    widget.question_combo.setCurrentIndex(widget.question_combo.findData(question))
    assert widget.study_rows.select_id(study)
    widget._select_study(study)
    guided = widget.model.open_study(study, context_filters=widget._context_filters(), remember=False)
    panel = widget.detail.selected_panel_id()
    widget._set_mode("browse")
    assert widget.study_rows.select_id(study)
    widget._select_study(study)
    browse = widget.model.open_study(study, context_filters=widget._context_filters(), remember=False)
    assert guided == browse and panel == widget.detail.selected_panel_id()
    first = StudyDashboardModel(guided, initial_panel_id=panel)
    second = StudyDashboardModel(browse, initial_panel_id=panel)
    assert first.state == second.state
    assert first.panel(panel) == second.panel(panel)
    for hero in (True, False):
        assert first.side_query(panel, hero) == second.side_query(panel, hero)
    assert not widget.model.history.recent


def test_scope_clear_restore_and_unmapped_studies(qtbot, tmp_path):
    source = builtin_studies().get("srp_pfr_ip_flop")
    from dataclasses import replace

    registry = StudyRegistry((source, replace(source, id="extra", questions=("cbet", "facing-cbet")),
                              replace(source, id="legacy", questions=())))
    path = tmp_path / "history.json"
    widget = make_widget(qtbot, path, registry)
    widget.guided_mode_action.trigger()
    widget.question_combo.setCurrentIndex(widget.question_combo.findData("cbet"))
    assert widget.list_heading.text().endswith("2")
    assert not widget.study_rows.select_id("legacy")
    widget.clear_question_button.click()
    assert widget.list_heading.text().endswith("3")
    widget.question_combo.setCurrentIndex(widget.question_combo.findData("facing-cbet"))
    widget._back_to_list()
    assert widget._question_id == "facing-cbet"
    widget.clear_question_button.click()
    assert widget._question_id is None
    widget.search_edit.setText("unmatched search text")
    assert widget.study_list.count() == 0
    widget.search_edit.clear()
    assert json.loads(widget.discovery.path.read_text())["mode"] == "guided"
    restored = make_widget(qtbot, path, registry)
    assert restored._mode == "guided" and restored._question_id is None
    restored._set_mode("browse")
    assert restored.study_rows.select_id("legacy")


def test_no_question_metadata_keeps_browse_available(qtbot, tmp_path):
    from dataclasses import replace

    source = builtin_studies().get("srp_pfr_ip_flop")
    widget = make_widget(qtbot, tmp_path / "history.json", StudyRegistry((replace(source, questions=()),)))
    assert not widget.guided_mode_action.isEnabled()
    assert widget.study_rows.select_id(source.id)


def test_unavailable_guided_mode_restores_browse_without_rewriting(tmp_path):
    from fpdb_3_legacy.research_study_preferences import DiscoveryPreferences, StudyDiscoveryPreferences

    path = tmp_path / "discovery.json"
    assert StudyDiscoveryPreferences(path, games=()).save(DiscoveryPreferences(mode="guided"))
    original = path.read_bytes()
    restored = StudyDiscoveryPreferences(path, games=(), guided_available=False).load()
    assert restored.preferences.mode == "browse"
    assert restored.reasons == ("guided-unavailable",)
    assert path.read_bytes() == original


@pytest.mark.parametrize("language", ["en", "fr_FR"])
def test_question_labels_translate_without_changing_ids(qtbot, tmp_path, monkeypatch, language):
    import builtins
    import gettext
    import io
    from pathlib import Path

    from fpdb_3_legacy.i18n_compile import generate_mo, parse_po

    def translate(text):
        return text
    if language == "fr_FR":
        catalogue = Path("locale/fpdb-fr_FR.po")
        translate = gettext.GNUTranslations(io.BytesIO(generate_mo(parse_po(catalogue)))).gettext
    monkeypatch.setattr(builtins, "_", translate, raising=False)
    widget = make_widget(qtbot, tmp_path / "history.json")
    widget._set_mode("guided")
    index = widget.question_combo.findData("cbet")
    assert index > 0
    assert translate("When should I c-bet?") in widget.question_combo.itemText(index)
    widget.question_combo.setCurrentIndex(index)
    assert widget._question_id == "cbet"
