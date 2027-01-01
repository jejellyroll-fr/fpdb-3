"""Render an independently installed synthetic stat study in the native dashboard."""

from dataclasses import replace

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy import stat_editor, stat_packs, study_layout_gallery
from fpdb_3_legacy.analytics_query import run_query
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.GuiStudyLayouts import default_layout
from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from fpdb_3_legacy.research_study_layouts import open_layout
from tests.helpers import pack_gallery as gallery_fixtures
from tests.qt import test_gui_study_dashboard

dashboard_db = test_gui_study_dashboard.dashboard_db

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("size", [(1100, 760), (640, 700)])
def test_offline_stat_dashboard_renders_both_panels(qtbot, dashboard_db, tmp_path, size):
    archive = gallery_fixtures.stat_pack(tmp_path, "example.stats")
    source, target = tmp_path / "source", tmp_path / "offline"
    stat_packs.install_pack(archive, source)
    registry = study_explorer_registry(packs_dir=source)
    layout = replace(default_layout(registry, "stats-example.stats", "Synthetic statistics"), comparison="hero_vs_field")
    package = study_layout_gallery.package_bytes(layout, "example.study", "1.0.0", registry=registry)

    stat_packs.install_pack(archive, target)
    offline = study_explorer_registry(packs_dir=target)
    restored = study_layout_gallery.read_package(package, registry=offline)[2]
    model = open_layout(restored, offline)
    dashboard = GuiStudyDashboard(db=dashboard_db, model=model, layout_registry=offline)
    qtbot.addWidget(dashboard)
    dashboard.resize(*size)
    dashboard.show()
    try:
        for index, panel_id in enumerate(model.panel_ids()):
            dashboard.panel_list.setCurrentRow(index)
            fingerprint = model.fingerprint(panel_id)
            qtbot.waitUntil(lambda fingerprint=fingerprint: fingerprint in dashboard._results, timeout=15000)
            status, table = dashboard._pages[panel_id]
            assert "Panel unavailable" not in status.text()
            assert table.columnCount() > 0
            assert "Hero:" in dashboard.sample_label.text() or "Selected population:" in dashboard.sample_label.text()
            assert dashboard.panel_stack.currentIndex() == index
            assert not dashboard.grab().isNull()
            assert dashboard.grab().save(str(tmp_path / f"panel-{index}.png"))
        dashboard.panel_list.setFocus()
        qtbot.keyClick(dashboard.panel_list, Qt.Key.Key_Up)
        assert model.state.active_panel == model.panel_ids()[0]
    finally:
        dashboard.shutdown_workers()


def test_custom_stat_values_match_queries_and_empty_rates_are_undefined(qtbot, dashboard_db, tmp_path):
    draft = {"name": "user.editor.control.stat", "metric": "frequency",
             "filters": {"game": "holdem", "street": "preflop"},
             "numerator": {"action_taken": "raises"},
             "display": {"label": {"en": "Control"}, "format": "percentage", "min_sample": 0}}
    pack = stat_editor.save_draft(draft, "control", tmp_path / "source")
    archive = tmp_path / "control.fpdbstats"
    stat_packs.export_pack(pack.id, archive, tmp_path / "source")
    stat_packs.install_pack(archive, tmp_path / "offline")
    registry = study_explorer_registry(packs_dir=tmp_path / "offline")
    layout = replace(default_layout(registry, "stat-user.editor.control.stat", "Control"), comparison="hero_vs_field")
    package = study_layout_gallery.package_bytes(layout, "example.control", "1.0.0", registry=registry)
    model = open_layout(study_layout_gallery.read_package(package, registry=registry)[2], registry)
    dashboard = GuiStudyDashboard(db=dashboard_db, model=model, layout_registry=registry)
    qtbot.addWidget(dashboard)
    try:
        qtbot.waitUntil(lambda: model.fingerprint("overview") in dashboard._results, timeout=15000)
        table = dashboard._pages["overview"][1]
        headers = [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())]
        for side, hero in (("Hero", True), ("Field", False)):
            expected = run_query(dashboard_db, model.side_query("overview", hero))
            assert expected.total_opportunities > 0
            row = next(i for i in range(table.rowCount()) if table.item(i, headers.index("Population")).text() == side)
            assert table.item(row, headers.index("Decisions")).text() == f"{expected.total_opportunities:,}"
            assert table.item(row, headers.index("Actions")).text() == f"{expected.total_actions:,}"
            rate = expected.rows[0].frequency_bp
            assert table.item(row, headers.index("Metric value")).text() == f"{rate / 100:.1f}%"
        assert GuiStudyDashboard._display(0, "value", {"unit": "bp", "opportunities": 0}) == "—"
        assert GuiStudyDashboard._display(0, "value", {"unit": "bp", "opportunities": 1}) == "0.0%"
        assert GuiStudyDashboard._display(2, "value", {"unit": "bp", "opportunities": 4, "frequency_bp": 5000}) == "50.0%"
        assert GuiStudyDashboard._display(7500, "value", {"unit": "bp", "opportunities": 4}) == "75.0%"
    finally:
        dashboard.shutdown_workers()
