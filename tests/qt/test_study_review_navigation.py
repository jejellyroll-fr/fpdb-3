"""The review dialog leaves the originating study unchanged."""

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox

import fpdb_3_legacy.GuiStudyDashboard as dashboard_module
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel

pytestmark = pytest.mark.qt


def test_review_requires_hero_and_rechecks_after_confirmation(qtbot, monkeypatch):
    import fpdb_3_legacy.study_review_provider as provider

    tags = [SimpleNamespace(id=1, name="Study"), SimpleNamespace(id=2, name="Study")]

    class Repository:
        def __init__(self, _db):
            pass

        def list_tags(self):
            return tags

    monkeypatch.setattr(provider, "HandBookmarkRepository", Repository)
    monkeypatch.setattr(dashboard_module, "_DashboardWorker", None)
    monkeypatch.setattr(GuiStudyDashboard, "_load_active_panel", lambda self: None)
    selection = StudyExplorerModel().open_study("srp_pfr_ip_flop", context_filters={"hero": True}, remember=False)
    widget = GuiStudyDashboard(db=SimpleNamespace(sql={}, get_cursor=lambda: None), selection=selection)
    qtbot.addWidget(widget)
    opened, errors = [], []
    monkeypatch.setattr(widget, "_show_review_dashboard", lambda model, name, warning: opened.append((model, name)))
    monkeypatch.setattr(dashboard_module.QInputDialog, "getItem", lambda *args: (args[3][1], True))
    monkeypatch.setattr(dashboard_module.QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(dashboard_module.QMessageBox, "warning", lambda *args: errors.append(args))
    widget._open_review_tag()
    assert len(opened) == 1 and not widget.model.state.cross_filters
    assert opened[0][0].state.cross_filters[0].name == "hand_tag_any"
    assert opened[0][0].state.cross_filters[0].value == [2]

    def remove_tag(*_args):
        tags.clear()
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(dashboard_module.QMessageBox, "question", remove_tag)
    widget._open_review_tag()
    assert len(opened) == 1 and errors
