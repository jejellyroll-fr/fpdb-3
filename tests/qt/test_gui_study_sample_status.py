"""Render numeric sample states in the real Qt dashboard."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.analytics_query import QueryResult, QueryRow
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.research_studies import builtin_studies
from fpdb_3_legacy.research_study_dashboard import DashboardComparison
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def result(count, *, distribution=False):
    group = {"response": "check"} if distribution else {"position": 0}
    rows = [QueryRow(group, count, 0, 0.0, "bp", 0)] if count else []
    return QueryResult(rows, SimpleNamespace(metric="frequency"))


@pytest.fixture(params=["table", "distribution"])
def dashboard(request, qtbot, tmp_path, monkeypatch):
    from fpdb_3_legacy.GuiDrillDown import SourceHandsPane

    study_id = "srp_pfr_ip_flop" if request.param == "table" else "srp_defender_oop_flop"
    selection = StudyExplorerModel(builtin_studies(), tmp_path / "history.json").open_study(study_id, remember=False)
    monkeypatch.setattr(GuiStudyDashboard, "_run_panel", lambda *_args: None)
    monkeypatch.setattr(SourceHandsPane, "set_context", lambda *_args, **_kwargs: None)
    page = GuiStudyDashboard(db=object(), selection=selection)
    qtbot.addWidget(page)
    panel = page.model.state.active_panel
    assert (panel in page._distribution_widgets) is (request.param == "distribution")
    return page, panel, request.param == "distribution"


@pytest.mark.parametrize("count", [0, 1, 10, 149, 150, 151, 200, 1000])
def test_render_counts_and_zero_actions(dashboard, count):
    page, panel, distribution = dashboard
    page._render_result(panel, result(count, distribution=distribution))
    status, table = page._pages[panel]
    text = status.text()
    assert ("No matching" in text) is (count == 0)
    if count:
        assert "0 matching actions" in text
        assert table.rowCount() == 1
        assert ("Low sample" in text) is (count < 150)
    else:
        assert table.rowCount() == 0


@pytest.mark.parametrize("hero,field", [(0, 0), (0, 234), (150, 252), (301, 200), (234, 0)])
def test_render_each_population_without_global_false_empty(dashboard, hero, field):
    page, panel, distribution = dashboard
    page._render_result(
        panel, DashboardComparison(result(hero, distribution=distribution), result(field, distribution=distribution))
    )
    status, table = page._pages[panel]
    text = status.text()
    note = text.split(".", 1)[1].lstrip() if not distribution else text.lstrip()
    assert note.startswith("No matching decisions for this context.") is (hero == field == 0)
    assert ("Hero: No matching decisions" in text) is (hero == 0 and field != 0)
    assert ("Field: No matching decisions" in text) is (field == 0 and hero != 0)
    assert table.rowCount() == int(hero > 0) + int(field > 0)


def test_unknown_count_and_localized_display_do_not_trigger_empty(dashboard, monkeypatch):
    page, panel, distribution = dashboard
    unknown = SimpleNamespace(rows=[], compiled=SimpleNamespace(metric="frequency"))
    page._render_result(panel, unknown)
    status, _ = page._pages[panel]
    assert "Sample size unavailable" in (status.text() + page.sample_label.text())
    assert "No matching" not in status.text()
    monkeypatch.setattr(GuiStudyDashboard, "_sample_text", staticmethod(lambda _result: "150 décisions"))
    page._render_result(panel, result(150, distribution=distribution))
    assert "No matching" not in status.text()
    assert "0 matching actions" in status.text()


def test_partial_classification_and_matrix_keep_specific_warnings(qtbot, tmp_path, monkeypatch):
    from fpdb_3_legacy.GuiDrillDown import SourceHandsPane
    from fpdb_3_legacy.hand_state_composition import CategoryCount, Composition

    selection = StudyExplorerModel(builtin_studies(), tmp_path / "history.json").open_study(
        "srp_pfr_ip_flop",
        remember=False,
    )
    monkeypatch.setattr(GuiStudyDashboard, "_run_panel", lambda *_args: None)
    monkeypatch.setattr(SourceHandsPane, "set_context", lambda *_args, **_kwargs: None)
    page = GuiStudyDashboard(db=object(), selection=selection)
    qtbot.addWidget(page)
    partial = Composition(
        "made_hand",
        "Made hand",
        200,
        10,
        190,
        (CategoryCount("pair", "Pair", 10, 10000, True),),
        "partition",
        150,
    )
    page._render_result("strength", partial)
    status, table = page._pages["strength"]
    assert "10/200 classified decisions" in status.text()
    assert "Low known-card sample" in status.text()
    assert "No matching" not in status.text()
    assert table.rowCount() == 1

    matrix = QueryResult(
        [QueryRow({"board_suit": "rainbow", "board_pairing": "unpaired"}, 10, 0, 0.0, "bp", 0)],
        SimpleNamespace(metric="frequency"),
    )
    page._render_result("board", matrix)
    status, table = page._pages["board"]
    assert "populated cells are below the minimum sample" in status.text()
    assert "No matching" not in status.text()
    assert table.rowCount() > 0
    decision_column = next(
        column for column in range(table.columnCount()) if table.horizontalHeaderItem(column).text() == "Decisions"
    )
    assert any(table.item(row, decision_column).text() == "10" for row in range(table.rowCount()))


def test_sample_messages_use_runtime_translation(monkeypatch):
    import builtins

    translations = {
        "Hero: {hero} · Field: {field}": "Héros {hero} / Champ {field}",
        "{count} decisions": "{count} décisions",
        "No matching decisions for this context.": "Aucune décision.",
        "{side}: {message}": "{side} = {message}",
        "Field": "Champ",
        "0 matching actions in {count} decisions.": "Aucune action sur {count}.",
    }
    monkeypatch.setattr(builtins, "_", lambda message: translations.get(message, message), raising=False)
    assert GuiStudyDashboard._sample_text(result(150)) == "150 décisions"
    notes = GuiStudyDashboard._sample_notes(DashboardComparison(result(150), result(0)), 150)
    assert "Champ = Aucune décision." in notes
    assert "0 matching actions" not in notes
    assert "Aucune action sur 150." in notes
    assert (
        GuiStudyDashboard._sample_text(DashboardComparison(result(150), result(0)))
        == "Héros 150 décisions / Champ 0 décisions"
    )


def test_single_decision_uses_singular_messages():
    note = GuiStudyDashboard._sample_notes(result(1), 150)
    assert "1 decision (" in note
    assert "0 matching actions in 1 decision." in note
    assert "1 decisions" not in note

@pytest.mark.parametrize("hero,field", [(0, 0), (0, 50), (50, 0), (50, 100)])
def test_hands_use_hand_counts_and_never_decision_threshold(hero, field):
    comparison = DashboardComparison(SimpleNamespace(total_matches=hero), SimpleNamespace(total_matches=field))
    note = GuiStudyDashboard._sample_notes(comparison, 150)
    assert "decisions" not in note
    assert "Low sample" not in note
    if hero == field == 0:
        assert note.count("No matching hands") == 1
        assert "Hero:" not in note and "Field:" not in note
    elif hero == 0:
        assert "Hero: No matching hands" in note
    elif field == 0:
        assert "Field: No matching hands" in note
    else:
        assert not note
