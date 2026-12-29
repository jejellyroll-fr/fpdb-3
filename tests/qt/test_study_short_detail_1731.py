"""The Study Explorer detail remains actionable in short desktop hosts."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMainWindow, QTabWidget

from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = pytest.mark.qt


@pytest.fixture
def host(qtbot, tmp_path):
    window = QMainWindow()
    tabs = QTabWidget()
    window.setCentralWidget(tabs)
    explorer = GuiStudyExplorer(state_path=tmp_path / "history.json")
    tabs.addTab(explorer, "Study Explorer")
    qtbot.addWidget(window)
    window.resize(785, 396)
    window.show()
    qtbot.wait(30)
    return window, explorer


def _fully_visible(widget, host):
    return (
        widget.isVisibleTo(host)
        and not widget.visibleRegion().isEmpty()
        and host.rect().contains(widget.mapTo(host, widget.rect().topLeft()))
        and host.rect().contains(widget.mapTo(host, widget.rect().bottomRight()))
    )


@pytest.mark.parametrize("study_id", ["preflop_rfi", "plo_river_srp_bb_facing_barrel", "mtt_preflop_rfi"])
def test_short_host_keeps_panel_selection_and_open_action(host, qtbot, study_id):
    window, explorer = host
    assert (window.width(), window.height()) == (785, 396)
    assert explorer.study_rows.select_id(study_id)
    explorer.pane_switcher.set_active(1)
    qtbot.wait(30)
    detail = explorer.detail
    assert detail._pinned_action
    assert _fully_visible(explorer.open_button, window)
    assert _fully_visible(detail.panels, window)
    assert detail.panels.count() > 0
    detail._summary_toggle.click()
    qtbot.wait(20)
    assert detail._scroll.isVisibleTo(window)
    assert _fully_visible(explorer.open_button, window)
    detail._summary_toggle.click()
    selected_panel = explorer.selected_panel_id()
    with qtbot.waitSignal(explorer.study_opened, timeout=1000):
        explorer.open_button.click()
    window.resize(1440, 900)
    qtbot.wait(30)
    assert not detail._pinned_action
    assert explorer.selected_panel_id() == selected_panel
    assert _fully_visible(explorer.open_button, window)
    window.activateWindow()
    explorer.open_button.setFocus()
    qtbot.waitUntil(explorer.open_button.hasFocus)
    window.resize(785, 396)
    qtbot.wait(30)
    assert detail._pinned_action
    assert _fully_visible(explorer.open_button, window)
    window.activateWindow()
    detail.panels.setFocus()
    qtbot.waitUntil(detail.panels.hasFocus)
    qtbot.keyClick(detail.panels, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: explorer.pane_switcher.active() == 0)


def test_empty_short_detail_never_enables_open(host, qtbot):
    window, explorer = host
    explorer.search_edit.setText("no matching study 1731")
    explorer.pane_switcher.set_active(1)
    qtbot.wait(20)
    assert _fully_visible(explorer.open_button, window)
    assert not explorer.open_button.isEnabled()
    assert not explorer.detail.panels.isVisibleTo(window)


@pytest.mark.parametrize("theme", ["dark_teal.xml", "light_blue.xml"])
def test_short_themed_host_preserves_actions_and_research_destinations(qtbot, tmp_path, theme):
    with application_state():
        switch_theme_like_the_app(theme)
        window = QMainWindow()
        tabs = QTabWidget()
        window.setCentralWidget(tabs)
        explorer = GuiStudyExplorer(state_path=tmp_path / "history.json")
        tabs.addTab(explorer, "Study Explorer")
        qtbot.addWidget(window)
        window.resize(785, 396)
        window.show()
        qtbot.wait(30)
        assert (window.width(), window.height()) == (785, 396)
        explorer.pane_switcher.set_active(1)
        qtbot.wait(30)
        assert _fully_visible(explorer.open_button, window)
        assert explorer.detail.panels.height() >= explorer.detail.panels.fontMetrics().height()
        assert explorer.research_menu_button.isVisibleTo(window)
        actions = explorer.research_menu.actions()
        assert len(actions) == 3
        for action, signal in zip(actions, (
            explorer.advanced_requested, explorer.differences_requested, explorer.longitudinal_requested,
        ), strict=True):
            with qtbot.waitSignal(signal, timeout=1000):
                action.trigger()
        window.close()
