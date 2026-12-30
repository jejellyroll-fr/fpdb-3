"""Assembled Study Explorer state transitions on a disposable synthetic profile."""

from dataclasses import replace
from threading import Event

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel
from tests.qt import test_study_assembled_acceptance as assembled
from tests.qt.test_study_assembled_acceptance import _open_host

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture(scope="module")
def study_config(tmp_path_factory):
    yield from assembled.study_config.__wrapped__(tmp_path_factory)


def _open_dashboard(host, qtbot):
    explorer = host.nb.currentWidget()
    explorer.search_edit.setText("First in")
    qtbot.waitUntil(lambda: explorer.study_list.count() > 0)
    explorer.pane_switcher.set_active(1)
    explorer.open_button.click()
    dashboard = host.nb.currentWidget()
    assert isinstance(dashboard, GuiStudyDashboard)
    return explorer, dashboard


def test_loading_failure_and_retry_in_host(qtbot, tmp_path, monkeypatch, study_config):
    entered, release = Event(), Event()
    original = StudyDashboardModel.execute_panel
    fail = [True]

    def controlled(model, db, panel_id):
        entered.set()
        if not release.wait(10):
            raise RuntimeError("Synthetic gate timed out")
        if fail[0]:
            raise RuntimeError("Synthetic panel unavailable")
        return original(model, db, panel_id)

    monkeypatch.setattr(StudyDashboardModel, "execute_panel", controlled)
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, 705, 920)
    dashboard = None
    try:
        _, dashboard = _open_dashboard(host, qtbot)
        qtbot.waitUntil(entered.is_set, timeout=10000)
        panel = dashboard.model.state.active_panel
        status, _ = dashboard._pages[panel]
        assert "Loading" in dashboard.sample_label.text()
        assert "Loading" in status.text()
        release.set()
        qtbot.waitUntil(lambda: "Synthetic panel unavailable" in status.text(), timeout=15000)
        assert "unavailable" in status.text().lower()
        fail[0] = False
        dashboard.refresh()
        qtbot.waitUntil(lambda: bool(dashboard._results), timeout=15000)
        assert "Synthetic panel unavailable" not in status.text()
        assert "Low sample" in dashboard._sample_notes(
            next(iter(dashboard._results.values()))[0], dashboard.model.panel_minimum()
        )
    finally:
        release.set()
        if dashboard is not None:
            dashboard.shutdown_workers()


def test_full_and_compact_hosts_preserve_independent_empty_and_long_search(qtbot, tmp_path, monkeypatch, study_config):
    full = _open_host(qtbot, tmp_path / "full", monkeypatch, study_config, 1440, 900)
    compact = _open_host(qtbot, tmp_path / "compact", monkeypatch, study_config, 705, 920)
    full.move(0, 0)
    compact.move(1440, 0)
    a, b = full.nb.currentWidget(), compact.nb.currentWidget()
    a.search_edit.setText("First in")
    qtbot.waitUntil(lambda: a.study_list.count() > 0)
    long_query = "unavailable study " * 40
    b.search_edit.setText(long_query)
    qtbot.waitUntil(lambda: b.study_list.count() == 0)
    assert b.empty_label.isVisibleTo(compact)
    assert b.empty_label.text()
    assert not b.open_button.isEnabled()
    assert a.search_edit.text() == "First in"
    assert a.study_list.count() > 0
    b.search_edit.clear()
    qtbot.waitUntil(lambda: b.study_list.count() > 0)
    assert b.open_button.isEnabled()


def test_unavailable_panel_keeps_reason_and_cannot_be_selected(qtbot, tmp_path, monkeypatch, study_config):
    original = StudyDashboardModel.panel
    targets = set()
    reason = "This panel requires a classified decision for the selected population. " * 3

    def unavailable(model, panel_id, *, with_cross_filters=True):
        compiled = original(model, panel_id, with_cross_filters=with_cross_filters)
        if hasattr(model, "_state") and panel_id == next(
            (p for p in reversed(model.panel_ids()) if p != model.state.active_panel), None
        ):
            targets.add(panel_id)
            return replace(compiled, unavailable_reason=reason)
        return compiled

    monkeypatch.setattr(StudyDashboardModel, "panel", unavailable)
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, 705, 920)
    _, dashboard = _open_dashboard(host, qtbot)
    try:
        assert len(targets) == 1
        target = targets.pop()
        index = dashboard.model.panel_ids().index(target)
        item = dashboard.panel_list.item(index)
        assert not item.flags() & Qt.ItemFlag.ItemIsEnabled
        assert item.toolTip() == reason
        status, _ = dashboard._pages[target]
        assert status.wordWrap()
        assert reason in status.text()
        active = dashboard.model.state.active_panel
        dashboard.panel_list.setCurrentRow(index)
        # Programmatic selection may change the list row, but the model must
        # reject an unavailable panel before starting a query.
        assert dashboard.model.state.active_panel == active
    finally:
        dashboard.shutdown_workers()
