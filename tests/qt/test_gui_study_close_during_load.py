"""A completed worker must not render after closing or removing a Study tab."""

from contextlib import contextmanager
from threading import Event, Timer

import pytest

import fpdb_3_legacy.GuiStudyDashboard as module
from fpdb_3_legacy.GuiDrillDown import SourceHandsPane
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("close", ["window", "tab"])
def test_close_while_worker_pending_does_not_render(qtbot, tmp_path, monkeypatch, close):
    started, release = Event(), Event()
    rendered = []

    @contextmanager
    def database(_db):
        yield object()

    def execute(_self, _db, _panel):
        started.set()
        assert release.wait(5)
        return object()

    monkeypatch.setattr(module, "worker_database", database)
    monkeypatch.setattr(StudyDashboardModel, "execute_panel", execute)
    monkeypatch.setattr(StudyDashboardModel, "stack_depth_note", lambda *_a, **_kw: None)
    monkeypatch.setattr(StudyDashboardModel, "evidence", lambda *_a, **_kw: object())
    monkeypatch.setattr(module, "format_evidence", lambda _e: "evidence")
    monkeypatch.setattr(SourceHandsPane, "set_context", lambda *_a, **_kw: None)
    monkeypatch.setattr(GuiStudyDashboard, "_render_result", lambda *_a: rendered.append("rendered"))
    selection = StudyExplorerModel(state_path=tmp_path / "history.json").open_study("srp_pfr_ip_flop", remember=False)
    page = GuiStudyDashboard(db=object(), selection=selection)
    qtbot.addWidget(page)
    page.show()
    assert started.wait(3)
    timer = Timer(0.05, release.set)
    timer.start()
    try:
        if close == "window":
            page.close()
        else:
            page.shutdown_workers()
        qtbot.wait(100)
        assert not rendered, "a completed worker rendered after close"
    finally:
        release.set()
        timer.join()
