"""Integrated Explorer, real tab factory and dashboard routing contracts."""

import importlib.machinery
import importlib.util
from dataclasses import replace
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
SOURCE = Path(__file__).resolve().parents[2] / "fpdb_3_legacy" / "fpdb.pyw"


def _desktop_module(monkeypatch):
    # Load the real desktop class without initializing a user's configuration.
    from fpdb_3_legacy import ConfigInitializer, Options

    monkeypatch.syspath_prepend(str(SOURCE.parent))
    loader = importlib.machinery.SourceFileLoader("study_explorer_desktop", str(SOURCE))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    options = SimpleNamespace(autoimport=False, log_level="EMPTY")
    with (
        patch.object(ConfigInitializer, "ensure_config_initialized"),
        patch.object(Options, "fpdb_options", return_value=(options, [])),
        patch("loggingFpdb.setup_logging"),
    ):
        loader.exec_module(module)
    return module.fpdb


def _window(qtbot, tmp_path, monkeypatch):
    desktop = _desktop_module(monkeypatch)
    window = SimpleNamespace(config=None, sql=None, tabs=[], requests=[])
    window._open_study_dashboard = MethodType(desktop._open_study_dashboard, window)
    window._open_difference_study = MethodType(desktop._open_difference_study, window)
    window._open_study_differences = lambda: None
    window._open_longitudinal_study = lambda: None
    def explorer_factory(*args, **kwargs):
        return GuiStudyExplorer(*args, **kwargs, state_path=tmp_path / "history.json")
    def dashboard_factory(*args, **kwargs):
        return GuiStudyDashboard(*args, **kwargs, db=object())
    module = SimpleNamespace(GuiStudyExplorer=explorer_factory, GuiStudyDashboard=dashboard_factory)
    def open_tab(_title, build, **_kwargs):
        tab = build(module)
        qtbot.addWidget(tab)
        window.tabs.append(tab)
    window.open_tab = open_tab
    monkeypatch.setattr(GuiStudyDashboard, "_load_active_panel",
                        lambda dashboard: window.requests.append((dashboard, dashboard.model.state.active_panel)))
    MethodType(desktop.tab_study_explorer, window)(None)
    return window


@pytest.mark.parametrize("study_id,count,default", [
    ("mtt_preflop_rfi", 7, "stack"),
    ("plo_river_srp_bb_facing_barrel", 15, None),
])
def test_all_panels_in_registry_order_and_default(qtbot, tmp_path, study_id, count, default):
    widget = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(widget)
    assert widget.study_rows.select_id(study_id)
    study = widget.model.registry.get(study_id)
    items = [widget.detail.panels.item(i).data(Qt.ItemDataRole.UserRole) for i in range(widget.detail.panels.count())]
    assert items == [panel.id for panel in study.panels]
    assert len(items) == count
    assert widget.selected_panel_id() == (default or study.default_panel or items[0])
    assert str(study.min_sample) in widget.detail.minimum.text()
    if study_id == "mtt_preflop_rfi":
        assert study.min_sample == 150


def test_mouse_keyboard_factory_and_independent_tabs(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path, monkeypatch)
    explorer = window.tabs[0]
    explorer.resize(1440, 900)
    explorer.show()
    explorer.search_edit.setText("c-bet")
    assert explorer.study_rows.select_id("srp_pfr_ip_flop")
    explorer.subject_combo.setCurrentIndex(explorer.subject_combo.findData(False))
    explorer.apply_filters_button.click()
    panel = next(p.id for p in explorer._selected.panels if p.title == "C-bet by board texture")
    row = next(i for i in range(explorer.detail.panels.count())
               if explorer.detail.panels.item(i).data(Qt.ItemDataRole.UserRole) == panel)
    explorer.detail.panels.setCurrentRow(row)
    qtbot.mouseClick(explorer.open_button, Qt.MouseButton.LeftButton)
    first = window.tabs[-1]
    assert window.requests == [(first, panel)]
    assert first.model.state.comparison == "field"
    assert first.model.state.active_panel == panel
    explorer.detail.panels.setCurrentRow(0)
    qtbot.keyClick(explorer.open_button, Qt.Key.Key_Space)
    second = window.tabs[-1]
    assert second is not first
    assert window.requests[-1] == (second, explorer.selected_panel_id())
    assert first.model.state.active_panel == panel
    assert explorer.search_edit.text() == "c-bet"
    assert explorer.study_rows.selected_id() == "srp_pfr_ip_flop"
    assert [entry["study_id"] for entry in explorer.model.history.recent] == ["srp_pfr_ip_flop"]


def test_variant_change_clears_stale_panel_and_preview_runs_no_queries(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path, monkeypatch)
    explorer = window.tabs[0]
    assert explorer.study_rows.select_id("plo_srp_pfr_ip_flop")
    explorer.detail.panels.setCurrentRow(1)
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData("5_omahahi"))
    assert explorer.selected_panel_id() == explorer._selected.default_panel
    assert not window.requests
    assert not explorer.model.history.recent


def test_differences_factory_keeps_focus_and_cross_filters(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path, monkeypatch)
    selection = window.tabs[0].model.open_study("srp_pfr_ip_flop", remember=False)
    detail = SimpleNamespace(selection=selection, panel_id="hands", cross_filters={"position": "btn"},
                             focus_filters={"response": "bet"}, row=SimpleNamespace(spot="C-bet"))
    window._open_difference_study(detail)
    dashboard = window.tabs[-1]
    assert window.requests == [(dashboard, "hands")]
    assert dashboard.model.state.focus_filters == {"response": "bet"}
    assert dashboard.model.panel_query("hands").filters["position"] == "btn"


def test_every_registered_study_has_a_complete_preview(qtbot, tmp_path):
    widget = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(widget)
    for study in widget.model.registry.studies:
        selection = widget.model.open_study(study.id, remember=False)
        widget.detail.set_selection(selection)
        panels = widget.detail.panels
        assert [panels.item(i).data(Qt.ItemDataRole.UserRole) for i in range(panels.count())] == [
            panel.id for panel in study.panels
        ]
        if widget.detail.open_button.isEnabled():
            assert widget.selected_panel_id() in {panel.id for panel in study.panels}
        assert widget.detail.context.text()
    assert not widget.model.history.recent


def test_return_opens_selected_panel_once(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path, monkeypatch)
    explorer = window.tabs[0]
    assert explorer.study_rows.select_id("srp_pfr_ip_flop")
    explorer.detail.panels.setCurrentRow(1)
    panel = explorer.selected_panel_id()
    qtbot.keyClick(explorer.detail.panels, Qt.Key.Key_Return)
    assert len(window.requests) == 1
    assert window.requests[0][1] == panel

def test_preview_without_default_and_without_compatible_panels(qtbot, tmp_path):
    widget = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(widget)
    selection = widget.model.open_study("mtt_preflop_rfi", remember=False)
    widget.detail.set_selection(None)
    widget.detail.set_selection(replace(selection, study=replace(selection.study, default_panel=None)))
    assert widget.selected_panel_id() == selection.study.panels[0].id
    plo = widget.model.open_study("plo_srp_pfr_ip_flop", remember=False)
    panel = replace(plo.study.panels[0], holdem_only=True)
    custom = replace(plo.study, panels=(panel,), default_panel=None)
    widget.detail.set_selection(replace(plo, study=custom))
    assert widget.selected_panel_id() is None
    assert not widget.open_button.isEnabled()
    assert widget.detail.unavailable_panels.text()
    assert widget.detail.unavailable_panels.focusPolicy() == Qt.FocusPolicy.StrongFocus

def test_filter_changes_keep_the_selected_panel(qtbot, tmp_path):
    explorer = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    assert explorer.study_rows.select_id("srp_pfr_ip_flop")
    explorer.detail.panels.setCurrentRow(1)
    panel = explorer.selected_panel_id()
    explorer.subject_combo.setCurrentIndex(explorer.subject_combo.findData(False))
    explorer.player_edit.setText("Alice")
    assert explorer.selected_panel_id() == panel
    explorer.table_combo.setCurrentIndex(1)
    explorer.stake_min_edit.setText("1")
    explorer.stake_max_edit.setText("5")
    explorer.apply_filters_button.click()
    assert "Field" in explorer.advanced_fields.summary()
    assert "6-max" in explorer.advanced_fields.summary()
    assert "1.0–5.0 BB" in explorer.advanced_fields.summary()


def test_recent_reorders_after_opening(qtbot, tmp_path):
    explorer = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    first, second = "srp_pfr_ip_flop", "mtt_preflop_rfi"
    explorer.model.history.remember(first, {})
    explorer.model.history.remember(second, {})
    explorer._choose_navigation(("collection", "recent"))
    assert explorer.study_rows.select_id(first)
    explorer._open_selected()
    assert explorer.study_rows.selected_id() == first
    assert explorer.study_list.item(0).data(Qt.ItemDataRole.UserRole) == first
    assert [entry["study_id"] for entry in explorer.model.history.recent][:2] == [first, second]


@pytest.mark.parametrize("initial_filter", [False, True])
def test_panel_can_be_selected_after_conflicting_filter_is_removed(qtbot, tmp_path, monkeypatch, initial_filter):
    from fpdb_3_legacy.research_study_explorer import StudyExplorerModel

    monkeypatch.setattr(GuiStudyDashboard, "_run_panel", lambda page, panel: page._pages[panel][0].setText("Loaded"))
    model = StudyExplorerModel(state_path=tmp_path / "history.json")
    from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel

    dashboard_model = StudyDashboardModel(model.open_study("preflop_facing_open", remember=False))
    if initial_filter:
        dashboard_model.add_cross_filter("response", "call")
    page = GuiStudyDashboard(db=object(), model=dashboard_model)
    qtbot.addWidget(page)
    if not initial_filter:
        page.add_cross_filter("response", "call")
    pending_serial = page._serial
    pending_fingerprint = page.model.fingerprint("overview")
    sizing = page.model.panel_ids().index("sizing")
    page.panel_list.setCurrentRow(sizing)
    assert page.model.state.active_panel == "overview"
    assert "Panel unavailable" in page._pages["overview"][0].text()
    # A worker started before the rejected selection must not erase the conflict.
    page._panel_done((object(), None, None, None), pending_serial, pending_fingerprint)
    assert "Panel unavailable" in page._pages["overview"][0].text()
    assert page.panel_list.item(sizing).flags() & Qt.ItemFlag.ItemIsEnabled
    page.remove_cross_filter("response")
    page.panel_list.setCurrentRow(sizing)
    assert page.model.state.active_panel == "sizing"
    assert page.context_label.text() == page._context_text()
    assert page._pages["sizing"][0].text() == "Loaded"


def test_recent_reorder_keeps_selected_row_visible(qtbot, tmp_path):
    explorer = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    for study in explorer.model.registry.studies[:8]:
        explorer.model.history.remember(study.id, {})
    explorer._choose_navigation(("collection", "recent"))
    explorer.resize(1440, 450)
    explorer.show()
    qtbot.wait(20)
    last = explorer.study_list.item(explorer.study_list.count() - 1).data(Qt.ItemDataRole.UserRole)
    assert explorer.study_rows.select_id(last)
    explorer.study_list.scrollToBottom()
    explorer._open_selected()
    item = explorer.study_list.currentItem()
    assert item.data(Qt.ItemDataRole.UserRole) == last
    assert explorer.study_list.viewport().rect().intersects(explorer.study_list.visualItemRect(item))
