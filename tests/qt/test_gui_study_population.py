"""Exercise the Explorer signal through the actual desktop tab factory and dashboard."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
from fpdb_3_legacy.research_studies import builtin_studies
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from tests.test_fpdb_lazy_default_paths import _load_method

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_factory_executes_the_selected_population_first(qtbot, tmp_path, monkeypatch):
    import fpdb_3_legacy.Database as database_module
    import fpdb_3_legacy.research_study_dashboard as dashboard_module

    monkeypatch.setattr(database_module, "Database", lambda *_args, **_kwargs: object())

    registry = builtin_studies()
    explorer = GuiStudyExplorer(registry=registry, state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    calls = []
    pages = []
    sides = []

    def execute(_db, compiled, **_kwargs):
        calls.append(dict(compiled.query.filters))
        return compiled.query.filters["hero"]

    def run_panel(page, panel_id):
        pages.append(page)
        page.model.execute_panel(object(), panel_id)

    monkeypatch.setattr(dashboard_module, "execute_panel", execute)
    monkeypatch.setattr(GuiStudyDashboard, "_run_panel", run_panel)
    from fpdb_3_legacy.GuiDrillDown import SourceHandsPane

    monkeypatch.setattr(
        SourceHandsPane, "set_context", lambda _self, _context, *, default_side: sides.append(default_side)
    )
    factory = _load_method("_open_study_dashboard", {})
    host = SimpleNamespace(config=None, sql=object())
    host.open_tab = lambda _name, build, **_kwargs: build(SimpleNamespace(GuiStudyDashboard=GuiStudyDashboard))
    explorer.study_opened.connect(lambda selection: factory(host, selection))
    model = StudyExplorerModel(registry, tmp_path / "other.json")
    failures = []
    for study in registry.studies:
        for choice in (True, False, None):
            selection = model.open_study(study.id, context_filters={"hero": choice}, remember=False)
            if not selection.available:
                continue
            calls.clear()
            sides.clear()
            explorer.study_opened.emit(selection)
            page = pages.pop()
            expected = [choice] if choice is not None else ([True, False] if study.default_comparison else [True])
            actual = [call["hero"] for call in calls]
            if actual != expected or page.comparison_combo.currentData() != (
                {True: "hero", False: "field"}[choice]
                if choice is not None
                else ("hero_vs_field" if study.default_comparison else "hero")
            ):
                failures.append((study.id, choice, actual, page.comparison_combo.currentData()))
            if choice is not None and sides[-1] != ("hero" if choice else "field"):
                failures.append((study.id, choice, "source side", sides[-1]))
            qtbot.addWidget(page)
            page.close()
    assert not failures, f"{len(failures)} incorrect initial populations: {failures[:5]}"


def test_non_comparing_custom_study_defaults_to_hero(tmp_path):
    model = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    selection = model.open_study(model.registry.studies[0].id, remember=False)
    selection = replace(selection, study=replace(selection.study, default_comparison=False))
    from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel

    assert StudyDashboardModel(selection).state.comparison == "hero"


def test_delayed_result_from_previous_side_cannot_render(qtbot, tmp_path, monkeypatch):
    from fpdb_3_legacy.GuiDrillDown import SourceHandsPane
    from fpdb_3_legacy.research_study_dashboard import COMPARISON_FIELD

    selection = StudyExplorerModel(builtin_studies(), tmp_path / "history.json").open_study(
        "srp_pfr_ip_flop",
        context_filters={"hero": True},
        remember=False,
    )
    monkeypatch.setattr(GuiStudyDashboard, "_run_panel", lambda *_args: None)
    monkeypatch.setattr(SourceHandsPane, "set_context", lambda *_args, **_kwargs: None)
    page = GuiStudyDashboard(db=object(), selection=selection)
    qtbot.addWidget(page)
    previous = page.model.fingerprint()
    page.comparison_combo.setCurrentIndex(page.comparison_combo.findData(COMPARISON_FIELD))
    assert page.model.state.comparison == COMPARISON_FIELD
    page._panel_done((object(), None, None, ""), page._serial, previous)
    assert previous not in page._results
    assert page.model.fingerprint() not in page._results


@pytest.mark.parametrize("default_comparison", [True, False])
@pytest.mark.parametrize(
    "subject,expected",
    [
        ("Any player", None),
        ("Hero", "hero"),
        ("Field", "field"),
    ],
)
def test_subject_selector_open_button_and_real_factory(
    qtbot,
    tmp_path,
    monkeypatch,
    default_comparison,
    subject,
    expected,
):
    import fpdb_3_legacy.Database as database_module
    import fpdb_3_legacy.research_study_dashboard as dashboard_module
    from fpdb_3_legacy.GuiDrillDown import SourceHandsPane
    from fpdb_3_legacy.research_studies import StudyRegistry

    study = replace(builtin_studies().get("srp_pfr_ip_flop"), default_comparison=default_comparison)
    registry = StudyRegistry((study,))
    explorer = GuiStudyExplorer(registry=registry, state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    monkeypatch.setattr(database_module, "Database", lambda *_args, **_kwargs: object())
    sides = []
    calls = []
    pages = []
    monkeypatch.setattr(
        SourceHandsPane, "set_context", lambda _self, _context, *, default_side: sides.append(default_side)
    )

    def execute(_db, compiled, **_kwargs):
        calls.append(compiled.query.filters["hero"])
        return object()

    def run_panel(page, panel_id):
        pages.append(page)
        page.model.execute_panel(object(), panel_id)

    monkeypatch.setattr(dashboard_module, "execute_panel", execute)
    monkeypatch.setattr(GuiStudyDashboard, "_run_panel", run_panel)
    factory = _load_method("_open_study_dashboard", {})
    host = SimpleNamespace(config=None, sql=object())
    host.open_tab = lambda _name, build, **_kwargs: build(SimpleNamespace(GuiStudyDashboard=GuiStudyDashboard))
    explorer.study_opened.connect(lambda selection: factory(host, selection))
    explorer.subject_combo.setCurrentIndex(explorer.subject_combo.findText(subject))
    assert explorer.study_list.count() == 1
    explorer.study_list.setCurrentRow(0)
    if expected is not None:
        assert not explorer.open_button.isEnabled()
        assert explorer.apply_filters_button.isEnabled()
        explorer.apply_filters_button.click()
    assert explorer.open_button.isEnabled()
    with qtbot.waitSignal(explorer.study_opened, timeout=1000):
        explorer.open_button.click()
    assert len(pages) == 1
    page = pages[0]
    qtbot.addWidget(page)
    mode = expected or ("hero_vs_field" if default_comparison else "hero")
    assert page.comparison_combo.currentData() == mode
    assert calls == ([True, False] if mode == "hero_vs_field" else [mode == "hero"])
    assert sides[-1] == ("field" if mode == "field" else "hero")


def test_incompatible_plo_panel_never_starts_a_worker(qtbot, monkeypatch):
    from fpdb_3_legacy.GuiDrillDown import SourceHandsPane
    from fpdb_3_legacy.research_studies import StudyPanelSpec, StudySpec, StudyUnavailable
    from fpdb_3_legacy.research_study_explorer import StudySelection

    study = StudySpec(
        id="custom_plo",
        title="PLO study",
        path=("preflop",),
        base_filters={"game": ["omahahi", "5_omahahi"]},
        variables=(),
        supported_games=("omahahi", "5_omahahi"),
        table_size=None,
        panels=(
            StudyPanelSpec("range", "Hold'em range", "range_grid", holdem_only=True),
            StudyPanelSpec("overview", "Overview", "frequency", "opportunities"),
        ),
        default_panel="range",
    )
    selection = StudySelection(study, effective_filters={"game": "5_omahahi"})
    calls = []
    monkeypatch.setattr(GuiStudyDashboard, "_run_panel", lambda _self, panel: calls.append(panel))
    monkeypatch.setattr(SourceHandsPane, "set_context", lambda *_args, **_kwargs: None)
    with pytest.raises(StudyUnavailable):
        GuiStudyDashboard(db=object(), selection=selection, initial_panel_id="range")
    assert not calls
    page = GuiStudyDashboard(db=object(), selection=selection)
    qtbot.addWidget(page)
    assert calls == ["overview"]
    range_row = page.panel_stack.indexOf(page._pages["range"][0].parentWidget())
    page._panel_changed(range_row)
    assert page.model.state.active_panel == "overview"
    assert calls == ["overview"]
