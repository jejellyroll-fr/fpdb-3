"""Readiness and measured coverage remain distinct across panel changes."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from fpdb_3_legacy.analytics_query import QueryResult, QueryRow
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
from fpdb_3_legacy.hand_state_composition import Composition
from fpdb_3_legacy.research_study_availability import panel_coverage
from fpdb_3_legacy.research_study_dashboard import DashboardComparison
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel

pytestmark = pytest.mark.qt


def frequency(count, actions=0):
    rows = [QueryRow({}, count, actions, None, "bp", 0)] if count else []
    return QueryResult(rows, SimpleNamespace(metric="frequency"))


@pytest.mark.parametrize(("count", "expected"), [
    (0, "No opportunities"), (149, "Below the declared minimum"),
    (150, "Meets the declared minimum"), (151, "Meets the declared minimum"),
])
def test_threshold_and_zero_actions_are_distinct(count, expected):
    text = GuiStudyDashboard._coverage_text(panel_coverage(frequency(count), 150, comparison="hero"))
    assert expected in text
    assert ("0 matching actions" in text) is (count > 0)


def test_side_counts_classification_and_hand_units():
    paired = panel_coverage(DashboardComparison(frequency(149), frequency(151, 3)), 150)
    text = GuiStudyDashboard._coverage_text(paired)
    assert "Hero: 149 decisions" in text and "Field: 151 decisions" in text
    assert "Below" in text and "Meets" in text and "3 matching actions" in text
    composition = Composition("made_hand", "Made hand", 200, 0, 200, (), "partition")
    text = GuiStudyDashboard._coverage_text(panel_coverage(composition, 150))
    assert "0/200 classified" in text and "200 unclassified" in text
    drill = SimpleNamespace(total_matches=12, total_hands=5)
    assert "12 decisions" in GuiStudyDashboard._sample_text(drill)
    assert "5 distinct hands" in GuiStudyDashboard._sample_text(drill)
    assert "Decision threshold not applied" in GuiStudyDashboard._coverage_text(
        panel_coverage(SimpleNamespace(total_matches=5), 150)
    )


def test_preview_is_pending_without_queries(qtbot, tmp_path, monkeypatch):
    import fpdb_3_legacy.research_studies as studies
    import fpdb_3_legacy.research_study_dashboard as dashboard

    def unexpected(*_args, **_kwargs):
        pytest.fail("Browsing ran a query")

    monkeypatch.setattr(studies, "run_query", unexpected)
    monkeypatch.setattr(dashboard, "run_query", unexpected)
    explorer = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    assert explorer.study_rows.select_id("plo_srp_pfr_ip_flop")
    assert "Compatible" in explorer.detail.reason.text()
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData("5_omahahi"))
    assert explorer.study_rows.select_id("plo_srp_pfr_ip_flop")
    assert explorer.detail.unavailable_panels.text()
    assert "sample" in explorer.detail.reason.text()
    minimum = explorer.detail._selection.study.min_sample
    if minimum:
        assert str(minimum) in explorer.detail.minimum.text()
    explorer.detail.set_pending_filters(True)
    assert explorer.detail.reason.text() == "Apply filters"
    assert not explorer.detail.open_button.isEnabled()
    assert not explorer.model.history.recent


def test_cached_panel_invalidates_late_worker(qtbot, tmp_path, monkeypatch):
    import fpdb_3_legacy.GuiStudyDashboard as module

    class Worker(QObject):
        finished_ok = Signal(object, int, str)
        failed = Signal(str, int, str)
        finished = Signal()

        def __init__(self, *_args):
            super().__init__()

        def start(self):
            pass

        def isRunning(self):  # pylint: disable=invalid-name - Qt API
            return False

    monkeypatch.setattr(module, "_DashboardWorker", Worker)
    selection = StudyExplorerModel(state_path=tmp_path / "history.json").open_study("srp_pfr_ip_flop", remember=False)
    dashboard = GuiStudyDashboard(db=object(), selection=selection)
    qtbot.addWidget(dashboard)
    assert "Loading" in dashboard.coverage_label.text()
    serial = dashboard._serial
    panel = dashboard.model.state.active_panel
    fingerprint = dashboard.model.fingerprint(panel)
    dashboard._results[fingerprint] = ("cached", None, None, None)
    rendered = []
    monkeypatch.setattr(dashboard, "_render_result", lambda *args: rendered.append(args))
    dashboard._run_panel(panel)
    dashboard._panel_done(("late", None, None, None), serial, fingerprint)
    assert rendered == [(panel, "cached")]
    assert dashboard._results[fingerprint][0] == "cached"
    dashboard._panel_failed("late failure", serial, fingerprint)
    assert "Loading" in dashboard.coverage_label.text()
