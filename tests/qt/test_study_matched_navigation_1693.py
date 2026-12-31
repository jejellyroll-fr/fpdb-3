"""A scoped difference opens a matched view and returns to the same dashboard."""

import pytest

from fpdb_3_legacy.gui_scoped_frequency import GuiScopedFrequency
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.research_matched_frequency import FieldFrequency
from fpdb_3_legacy.research_studies import builtin_studies
from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.study_review_provider import database_scope
from tests.qt import test_gui_study_dashboard

from tests.test_study_matched_provider_1693 import prepared

dashboard_db = test_gui_study_dashboard.dashboard_db

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_scoped_dashboard_returns_with_field_and_denominator(qtbot, dashboard_db, tmp_path, monkeypatch):  # noqa: F811 - fixture
    explorer = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    selection = explorer.open_study("srp_pfr_ip_flop", remember=False)
    model = StudyDashboardModel(selection)
    model.add_cross_filter("board_pairing", "paired")
    panel = model.state.active_panel
    filters = dict(model.panel(panel).query.filters)
    filters.pop("hero", None)
    provider = prepared(filters, profile=database_scope(dashboard_db))
    provider.study_id, provider.panel_id = model.state.study_id, panel
    from dataclasses import replace

    provider.result = replace(provider.result, field=FieldFrequency(1, 2, 1, 0))
    dashboard = GuiStudyDashboard(db=dashboard_db, model=model, matched_provider=provider)
    qtbot.addWidget(dashboard)
    before = dashboard.model.state
    seen = []

    def close_comparison(dialog):
        seen.append(dialog.frequency)
        return 0

    monkeypatch.setattr(GuiScopedFrequency, "exec", close_comparison)
    dashboard._update_matched_button()
    assert dashboard.matched_button.isEnabled()
    dashboard._open_matched_comparison()
    assert dashboard.model.state == before
    assert seen[0].return_context == before
    assert (seen[0].field.count, seen[0].field.opportunities) == (1, 2)
    assert seen[0].comparison.delta == 0.5
    dashboard.add_cross_filter("response", "fold")
    assert not dashboard.matched_button.isEnabled()
    dashboard.shutdown_workers()
